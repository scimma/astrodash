"""The SCiMMA agent response contract, as AstroDash's REST API answers it.

The contract is the shared spec in ``scimma/agent-response-contract``; this
module pins the tag it follows in :data:`CONTRACT_VERSION`. A refusal or error
on a converted route is a flat JSON object with ``code``, ``message`` and
``retryable``, plus ``param`` when one request parameter is at fault and
``retry_after_seconds`` (mirrored in ``Retry-After``) when a retry can help.

Codes are fixed snake_case values an agent branches on. A published code never
changes meaning, so a new reason gets a new code. The shared codes come first;
the rest are AstroDash's own and are listed with their meaning in the OpenAPI
document.
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Mapping
from typing import Any

from django.http import JsonResponse

from astrodash.core.exceptions import (
    AmbiguousDesignationException,
    AppException,
    ExternalServiceException,
    IncompleteSourceExportException,
    NoEligibleSpectrumException,
    StorageException,
    ValidationException,
)

logger = logging.getLogger(__name__)

#: The tag of ``scimma/agent-response-contract`` these responses follow.
CONTRACT_VERSION = "1.0"

# Shared codes (the contract's own list).
INVALID_PARAMETER = "invalid_parameter"
UNSUPPORTED_PARAMETER = "unsupported_parameter"
NOT_FOUND = "not_found"
METHOD_NOT_ALLOWED = "method_not_allowed"
LENGTH_REQUIRED = "length_required"
PAYLOAD_TOO_LARGE = "payload_too_large"
SIGN_IN_REQUIRED = "sign_in_required"
NOT_AVAILABLE = "not_available"
RATE_LIMITED = "rate_limited"
BUSY = "busy"
SERVICE_UNAVAILABLE = "service_unavailable"
INTERNAL_ERROR = "internal_error"

# AstroDash's own codes.
INVALID_SPECTRUM = "invalid_spectrum"
AMBIGUOUS_DESIGNATION = "ambiguous_designation"
NO_ELIGIBLE_SPECTRUM = "no_eligible_spectrum"
SOURCE_UNAVAILABLE = "source_unavailable"
SOURCE_INCOMPLETE = "source_incomplete"
REDSHIFT_NOT_ESTIMATED = "redshift_not_estimated"

#: What each code means, for the OpenAPI document. Retryable codes are the
#: ones a later identical request can succeed with.
CODE_DESCRIPTIONS: dict[str, str] = {
    INVALID_PARAMETER: (
        "A parameter is missing, malformed or out of range; param names it."
    ),
    UNSUPPORTED_PARAMETER: (
        "The parameter is not accepted on this route, so the request was not run."
    ),
    NOT_FOUND: "The path, or the resource it names, does not exist for this caller.",
    METHOD_NOT_ALLOWED: "The method is not supported on this path.",
    LENGTH_REQUIRED: (
        "The request has a body but declares no length, which the size cap needs."
    ),
    PAYLOAD_TOO_LARGE: "The request is over a documented byte cap; the message names it.",
    SIGN_IN_REQUIRED: (
        "The route needs a signed-in caller; this service does not offer sign-in "
        "yet, so it refuses everyone."
    ),
    NOT_AVAILABLE: "The route exists but is switched off on this deployment.",
    RATE_LIMITED: "This caller is over its rate limit; retry after the given time.",
    BUSY: "The service is at capacity for this work; retry after the given time.",
    SERVICE_UNAVAILABLE: (
        "A dependency the service needs is unavailable; retry after the given time."
    ),
    INTERNAL_ERROR: "The service failed. The message says nothing about the cause.",
    INVALID_SPECTRUM: (
        "The spectrum could not be read or classified as sent: an unreadable file, "
        "an unsupported format, or too few usable points."
    ),
    AMBIGUOUS_DESIGNATION: (
        "The object name matches more than one object; objects lists them so the "
        "caller can choose one."
    ),
    NO_ELIGIBLE_SPECTRUM: (
        "The object was found, but none of its spectra is public, of the object "
        "itself, and classifiable."
    ),
    SOURCE_UNAVAILABLE: (
        "The public archive could not be read within its bounds; retry later."
    ),
    SOURCE_INCOMPLETE: (
        "The public archive answered, but its listing could not be read in full, "
        "so no spectrum was chosen; retry later."
    ),
    REDSHIFT_NOT_ESTIMATED: (
        "No redshift could be estimated for this spectrum, type and age."
    ),
}

#: Codes a later identical request can succeed with.
RETRYABLE_CODES = frozenset(
    {RATE_LIMITED, BUSY, SERVICE_UNAVAILABLE, SOURCE_UNAVAILABLE, SOURCE_INCOMPLETE}
)

#: The fixed message of an unexpected failure. The exception goes to the log.
INTERNAL_MESSAGE = "The service failed to answer this request."

#: Seconds a caller is told to wait when a dependency is down.
UNAVAILABLE_RETRY_AFTER_SECONDS = 30


class ApiError(Exception):
    """A refusal or error on a contract route, rendered as the contract body.

    Attributes:
        code: The contract code.
        message: A reason a person can read.
        status: The HTTP status.
        param: The one request parameter at fault, if any.
        retry_after: Whole seconds for ``Retry-After``, if a retry can help.
        extra: Further members, such as the objects an ambiguous name matched.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status: int,
        param: str | None = None,
        retry_after: int | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> None:
        """Build the error.

        Args:
            code: One of the codes in :data:`CODE_DESCRIPTIONS`.
            message: A reason a person can read.
            status: The HTTP status.
            param: The one request parameter at fault, if any.
            retry_after: Whole seconds to wait before retrying, if any.
            extra: Further members to carry in the body.

        Raises:
            ValueError: If ``code`` is not a contract code.
        """
        if code not in CODE_DESCRIPTIONS:
            raise ValueError(f"unknown API error code: {code!r}")
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.param = param
        self.retry_after = retry_after
        self.extra = dict(extra or {})

    @property
    def retryable(self) -> bool:
        """Whether the same request can succeed later without change."""
        return self.code in RETRYABLE_CODES

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON body.

        Returns:
            ``code``, ``message``, ``retryable``, and ``param``,
            ``retry_after_seconds`` and any extra members when set.
        """
        body: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
        }
        if self.param is not None:
            body["param"] = self.param
        if self.retry_after is not None:
            body["retry_after_seconds"] = int(self.retry_after)
        body.update(self.extra)
        return body


def error_response(error: ApiError) -> JsonResponse:
    """Render an :class:`ApiError` as its JSON response.

    Args:
        error: The error.

    Returns:
        The response, with ``Retry-After`` when the error sets a retry time.
    """
    response = JsonResponse(error.to_dict(), status=error.status)
    if error.retry_after is not None:
        response["Retry-After"] = str(int(error.retry_after))
    return response


def _ambiguous(exc: AmbiguousDesignationException) -> ApiError:
    """The refusal for a name that matches more than one object."""
    return ApiError(
        AMBIGUOUS_DESIGNATION,
        exc.message,
        status=exc.status_code,
        param="params.objectName",
        extra={
            "objects": [
                {
                    "designation": str(item.get("designation", "")),
                    "object_type": str(item.get("object_type") or ""),
                    "redshift": item.get("redshift"),
                }
                for item in exc.objects
            ]
        },
    )


def from_exception(exc: BaseException) -> ApiError:
    """Map an exception raised while answering a request to its contract error.

    The application's exceptions each name what went wrong, and a caller is
    told that in their message. Anything else is an unexpected failure: it
    gets a fixed message, and the exception itself goes only to the log.

    Args:
        exc: The exception.

    Returns:
        The contract error to answer with.
    """
    if isinstance(exc, ApiError):
        return exc
    if isinstance(exc, AmbiguousDesignationException):
        return _ambiguous(exc)
    if isinstance(exc, NoEligibleSpectrumException):
        return ApiError(NO_ELIGIBLE_SPECTRUM, exc.message, status=exc.status_code)
    if isinstance(exc, IncompleteSourceExportException):
        return ApiError(
            SOURCE_INCOMPLETE,
            exc.message,
            status=exc.status_code,
            retry_after=UNAVAILABLE_RETRY_AFTER_SECONDS,
        )
    if isinstance(exc, ExternalServiceException):
        return ApiError(
            SOURCE_UNAVAILABLE,
            "WISeREP could not be read; retry later.",
            status=503,
            retry_after=UNAVAILABLE_RETRY_AFTER_SECONDS,
        )
    if isinstance(exc, StorageException):
        logger.error("API request failed on storage: %s", type(exc).__name__)
        return ApiError(
            SERVICE_UNAVAILABLE,
            "The service's storage is unavailable; retry later.",
            status=503,
            retry_after=UNAVAILABLE_RETRY_AFTER_SECONDS,
        )
    if isinstance(exc, ValidationException):
        return ApiError(INVALID_SPECTRUM, exc.message, status=exc.status_code)
    if isinstance(exc, AppException):
        if exc.status_code == 404:
            return ApiError(NOT_FOUND, exc.message, status=404)
        if 400 <= exc.status_code < 500:
            return ApiError(INVALID_SPECTRUM, exc.message, status=exc.status_code)
    logger.error("API request failed", exc_info=exc)
    return ApiError(INTERNAL_ERROR, INTERNAL_MESSAGE, status=500)


# The params keys a classification accepts, each with its type and bound.
MAX_NAME_LENGTH = 128
MAX_MODEL_TYPE_LENGTH = 64


def _as_number(value: Any) -> float | None:
    """Read a JSON number, or a decimal string, as a finite float."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None


def _check_string(name: str, value: Any, limit: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ApiError(
            INVALID_PARAMETER,
            f"{name} must be a non-empty string.",
            status=400,
            param=f"params.{name}",
        )
    if len(value) > limit:
        raise ApiError(
            INVALID_PARAMETER,
            f"{name} must be at most {limit} characters.",
            status=400,
            param=f"params.{name}",
        )
    return value


def _check_number(name: str, value: Any, low: float, high: float) -> float:
    number = _as_number(value)
    if number is None or not low <= number <= high:
        raise ApiError(
            INVALID_PARAMETER,
            f"{name} must be a number from {low:g} to {high:g}.",
            status=400,
            param=f"params.{name}",
        )
    return number


def _check_bool(name: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise ApiError(
            INVALID_PARAMETER,
            f"{name} must be true or false.",
            status=400,
            param=f"params.{name}",
        )
    return value


def _check_smoothing(name: str, value: Any) -> int:
    number = _as_number(value)
    if number is None or not number.is_integer() or not 0 <= number <= 50:
        raise ApiError(
            INVALID_PARAMETER,
            f"{name} must be a whole number from 0 to 50.",
            status=400,
            param=f"params.{name}",
        )
    return int(number)


_CLASSIFY_PARAMS = {
    "modelType": lambda n, v: _check_string(n, v, MAX_MODEL_TYPE_LENGTH),
    "objectName": lambda n, v: _check_string(n, v, MAX_NAME_LENGTH),
    "smoothing": _check_smoothing,
    "minWave": lambda n, v: _check_number(n, v, 0, 100000),
    "maxWave": lambda n, v: _check_number(n, v, 0, 100000),
    "knownZ": _check_bool,
    "zValue": lambda n, v: _check_number(n, v, 0, 10),
    "calculateRlap": _check_bool,
}


def parse_classify_params(raw: str | None) -> dict[str, Any]:
    """Parse and check the ``params`` form field of a classification request.

    Every key is checked by name: an unknown key is refused rather than
    ignored, so a misspelled setting never runs as its default, and each known
    key's value is checked for type and range. A number may be sent as a JSON
    number or a decimal string. The result holds only checked values, numbers
    as numbers, which is what a usage event may record.

    Args:
        raw: The ``params`` field as sent, a JSON object or nothing.

    Returns:
        The checked parameters.

    Raises:
        ApiError: ``invalid_parameter`` for malformed JSON or a bad value,
            ``unsupported_parameter`` for an unknown key.
    """
    if not raw:
        return {}
    try:
        params = json.loads(raw)
    except json.JSONDecodeError:
        raise ApiError(
            INVALID_PARAMETER,
            "params must be a JSON object.",
            status=400,
            param="params",
        ) from None
    if not isinstance(params, dict):
        raise ApiError(
            INVALID_PARAMETER,
            "params must be a JSON object.",
            status=400,
            param="params",
        )
    for name in params:
        if name not in _CLASSIFY_PARAMS:
            raise ApiError(
                UNSUPPORTED_PARAMETER,
                f"params.{name} is not a classification setting.",
                status=400,
                param=f"params.{name}",
            )
    checked = {
        name: _CLASSIFY_PARAMS[name](name, value) for name, value in params.items()
    }
    if "minWave" in checked and "maxWave" in checked:
        if checked["minWave"] >= checked["maxWave"]:
            raise ApiError(
                INVALID_PARAMETER,
                "minWave must be less than maxWave.",
                status=400,
                param="params.minWave",
            )
    return checked
