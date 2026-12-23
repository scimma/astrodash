"""The guard every reopened classification route passes before its body is read.

Classification and redshift estimation are CPU-bound and anonymous, so a
request is checked, in a fixed order, before anything is parsed: the
deployment's switch, then the declared body length, then the caller's rate
limit, then the concurrency slots. The caller's allowance is spent only once
the slots are held, so a refusal at any check spends none of it and never
reaches a classifier. The slots are given back when the view ends, however it
ends.
"""

from __future__ import annotations

import ipaddress
import logging
import math
import secrets
import time
from functools import wraps
from typing import Any, Callable

from django.core.cache import cache
from django.core.exceptions import BadRequest, SuspiciousOperation
from django.http import HttpRequest, HttpResponse
from django.http.multipartparser import MultiPartParserError
from django.utils.crypto import salted_hmac

from astrodash.api import contract
from astrodash.api.contract import ApiError, error_response
from astrodash.config.settings import get_settings
from astrodash.core import gate_config
from astrodash.core.usage.client_address import client_address
from astrodash.twins_upload_limits import (
    REFUSAL_ATTRIBUTE,
    CappedMemoryUploadHandler,
    UploadLimits,
    megabytes,
    site_slot_keys,
)


logger = logging.getLogger(__name__)

RATE_KEY_PREFIX = "api-rate:"
RATE_WINDOW_SECONDS = 60
RATE_KEY_SALT = "astrodash.api.rate-limit"


def caller_key(request: HttpRequest) -> str:
    """Return the keyed hash a caller's allowance is counted under.

    The address is read through the one function allowed to read it, reduced
    to its /64 when it is IPv6 (one subscriber usually holds a whole /64), and
    hashed with a key derived from ``SECRET_KEY``, so the stored key cannot be
    turned back into an address without the secret. The address itself is not
    kept or logged.

    Args:
        request: The incoming request.

    Returns:
        A hex digest naming the caller.
    """
    address = client_address(request)
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        normalized = address
    else:
        if parsed.version == 6:
            normalized = str(ipaddress.ip_network(f"{parsed}/64", strict=False))
        else:
            normalized = str(parsed)
    return salted_hmac(RATE_KEY_SALT, normalized, algorithm="sha256").hexdigest()


class RateWindow:
    """The caller's counter for the current minute.

    The counter expires when its minute ends, so a caller's hash is held for
    one limit window at most.
    """

    def __init__(self, request: HttpRequest, now: float | None = None) -> None:
        now = time.time() if now is None else now
        minute = int(now // RATE_WINDOW_SECONDS)
        self.key = f"{RATE_KEY_PREFIX}{caller_key(request)}:{minute}"
        self.retry_after = max(1, math.ceil((minute + 1) * RATE_WINDOW_SECONDS - now))
        self.limit = get_settings().api_rate_limit_per_minute

    def refusal(self) -> ApiError | None:
        """Return ``rate_limited`` when the caller has used this minute's allowance."""
        if (cache.get(self.key) or 0) < self.limit:
            return None
        return ApiError(
            contract.RATE_LIMITED,
            f"This address may send {self.limit} classification requests a "
            f"minute; retry in {self.retry_after} seconds.",
            status=429,
            retry_after=self.retry_after,
        )

    def spend(self) -> None:
        """Count one request against this minute's allowance."""
        if cache.add(self.key, 1, self.retry_after + 1):
            return
        cache.incr(self.key)


API_SLOT_KEY_PREFIX = "api-classify:slot:"


def _busy() -> ApiError:
    retry = get_settings().api_busy_retry_after_seconds
    return ApiError(
        contract.BUSY,
        f"The service is busy with other classifications; retry in {retry} seconds.",
        status=503,
        retry_after=retry,
    )


class SlotLeases:
    """One of the API's own slots and one site-wide heavy-work slot.

    Both are atomic ``cache.add`` entries that expire just after a web
    worker's request timeout, so a killed worker's slots free themselves.
    Unlike the twins gate, a store that cannot take the lease refuses rather
    than letting the work through.
    """

    def __init__(self) -> None:
        settings = get_settings()
        self.timeout = settings.api_slot_lease_seconds
        self.api_keys = [
            f"{API_SLOT_KEY_PREFIX}{i}"
            for i in range(max(1, settings.api_max_concurrent))
        ]
        self.held: list[str] = []
        # Each lease holds this request's own token, so a lease that expired
        # and was taken by another request is never released on its behalf.
        self.token = secrets.token_hex(16)

    def _take_one(self, keys: list[str]) -> bool:
        for key in keys:
            if cache.add(key, self.token, self.timeout):
                self.held.append(key)
                return True
        return False

    def acquire(self) -> ApiError | None:
        """Take both leases.

        Returns:
            None when both are held, else ``busy``.

        Raises:
            Exception: Whatever the cache raises; the caller refuses.
        """
        if self._take_one(self.api_keys) and self._take_one(site_slot_keys()):
            return None
        self.release()
        return _busy()

    def release(self) -> None:
        """Give back whatever :meth:`acquire` took."""
        held, self.held = self.held, []
        for key in held:
            try:
                if cache.get(key) == self.token:
                    cache.delete(key)
            except Exception as exc:  # noqa: BLE001 - leases expire on their own
                logger.warning("API slot not released: %s", type(exc).__name__)


def _store_unavailable() -> ApiError:
    return ApiError(
        contract.SERVICE_UNAVAILABLE,
        "The service cannot check its request limits right now; retry later.",
        status=503,
        retry_after=contract.UNAVAILABLE_RETRY_AFTER_SECONDS,
    )


def classification_enabled() -> bool:
    """Whether this deployment answers API classification and redshift.

    Returns:
        True only when the switch is on and ``SECRET_KEY`` is not the
        committed placeholder.
    """
    return bool(get_settings().api_classification_enabled) and (
        gate_config.signing_key_configured()
    )


def _closed() -> ApiError:
    return ApiError(
        contract.NOT_AVAILABLE,
        "Classification over the API is switched off on this deployment.",
        status=403,
    )


def api_upload_limits() -> UploadLimits:
    """The byte limits one API classification request must stay within.

    Returns:
        Limits allowing one file, with the request, the file and its decoded
        bytes all capped at the configured API maximum.
    """
    cap = get_settings().api_upload_max_bytes
    return UploadLimits(
        max_request_bytes=cap,
        max_files=1,
        max_file_bytes=cap,
        max_members=0,
        max_decompressed_bytes=cap,
        max_spectra=1,
    )


def _declared_length_refusal(request: HttpRequest, cap: int) -> ApiError | None:
    """Refuse a body with no declared length, or one declared over the cap."""
    raw = request.META.get("CONTENT_LENGTH")
    if raw in (None, ""):
        return ApiError(
            contract.LENGTH_REQUIRED,
            "Declare the request body's length (Content-Length).",
            status=411,
        )
    try:
        length = int(raw)
    except ValueError:
        return ApiError(
            contract.LENGTH_REQUIRED,
            "The request's Content-Length is not a number.",
            status=411,
        )
    if length > cap:
        return _too_large(cap)
    return None


def _too_large(cap: int) -> ApiError:
    return ApiError(
        contract.PAYLOAD_TOO_LARGE,
        f"API classification requests are limited to {megabytes(cap)} "
        f"({cap} bytes).",
        status=413,
    )


def _parse_under_cap(request: HttpRequest, limits: UploadLimits) -> ApiError | None:
    """Parse the body with the capped in-memory handler.

    The handler stops reading once the body passes the cap or carries more
    than one file, so nothing past the limit is read.

    Returns:
        The refusal when the body crossed a limit while it was read.
    """
    handler = CappedMemoryUploadHandler(request, limits)
    request.upload_handlers = [handler]
    try:
        request.POST  # noqa: B018 - parsing happens here, under the cap
    except (MultiPartParserError, BadRequest, SuspiciousOperation):
        return ApiError(
            contract.INVALID_PARAMETER,
            "The request body could not be read as multipart form data.",
            status=400,
        )
    if not getattr(request, REFUSAL_ATTRIBUTE, None):
        return None
    if handler.files > limits.max_files:
        return ApiError(
            contract.INVALID_PARAMETER,
            "Send one spectrum file per request.",
            status=400,
            param="file",
        )
    return _too_large(limits.max_request_bytes)


def classification_guard(
    view: Callable[..., HttpResponse],
) -> Callable[..., HttpResponse]:
    """Run the guard's checks in order, then the view.

    Args:
        view: The classify or redshift view.

    Returns:
        The guarded view.
    """

    @wraps(view)
    def guarded(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        if not classification_enabled():
            return error_response(_closed())
        limits = api_upload_limits()
        refusal = _declared_length_refusal(request, limits.max_request_bytes)
        if refusal is not None:
            return error_response(refusal)
        leases = SlotLeases()
        try:
            window = RateWindow(request)
            refusal = window.refusal()
            if refusal is None:
                refusal = leases.acquire()
            if refusal is None:
                window.spend()
        except Exception as exc:  # noqa: BLE001 - an unreachable store refuses
            logger.warning("API limiter store unavailable: %s", type(exc).__name__)
            leases.release()
            return error_response(_store_unavailable())
        if refusal is not None:
            return error_response(refusal)
        try:
            refusal = _parse_under_cap(request, limits)
            if refusal is not None:
                return error_response(refusal)
            return view(request, *args, **kwargs)
        finally:
            leases.release()

    return guarded
