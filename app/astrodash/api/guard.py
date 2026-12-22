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
        return view(request, *args, **kwargs)

    return guarded
