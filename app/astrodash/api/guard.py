"""The guard every reopened classification route passes before its body is read.

Classification and redshift estimation are CPU-bound and anonymous, so a
request is checked, in a fixed order, before anything is parsed: the
deployment's switch, then the declared body length, then the caller's rate
limit, then the concurrency slots. A refusal at any check spends none of the
caller's allowance and never reaches a classifier.
"""

from __future__ import annotations

from functools import wraps
from typing import Any, Callable

from django.http import HttpRequest, HttpResponse

from astrodash.api import contract
from astrodash.api.contract import ApiError, error_response
from astrodash.config.settings import get_settings
from astrodash.core import gate_config
from astrodash.twins_upload_limits import (
    REFUSAL_ATTRIBUTE,
    CappedMemoryUploadHandler,
    UploadLimits,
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


def _megabytes(n: int) -> str:
    return f"{n / (1024 * 1024):g} MB"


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
        f"API classification requests are limited to {_megabytes(cap)} "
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
    request.POST  # noqa: B018 - parsing happens here, under the cap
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
        refusal = _parse_under_cap(request, limits)
        if refusal is not None:
            return error_response(refusal)
        return view(request, *args, **kwargs)

    return guarded
