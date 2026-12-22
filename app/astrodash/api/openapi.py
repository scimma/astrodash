"""Serve the OpenAPI document of the deployment answering the request.

The document is hand-written in ``openapi.json`` beside this module, so it
ships in the image and its tests run in CI. A few values in it depend on the
deployment and are filled in here on each request: the running version, the
origin the request came to (as the only server), the limits from settings,
and the contract's error codes.
"""

from __future__ import annotations

import copy
import functools
import json
from pathlib import Path
from typing import Any

from django.conf import settings as django_settings
from django.http import HttpRequest, JsonResponse
from django.urls import reverse
from django.views.decorators.http import require_GET

from astrodash.api import contract
from astrodash.config.settings import get_settings

DOCUMENT_PATH = Path(__file__).resolve().parent / "openapi.json"


@functools.lru_cache(maxsize=1)
def _template() -> dict[str, Any]:
    return json.loads(DOCUMENT_PATH.read_text(encoding="utf-8"))


def _fill(value: Any, values: dict[str, Any]) -> Any:
    """Replace the ``{{name}}`` placeholders in the document template."""
    if isinstance(value, dict):
        return {key: _fill(item, values) for key, item in value.items()}
    if isinstance(value, list):
        filled: list[Any] = []
        for item in value:
            if item == "{{codes}}":
                filled.extend(sorted(contract.CODE_DESCRIPTIONS))
            else:
                filled.append(_fill(item, values))
        return filled
    if isinstance(value, str) and "{{" in value:
        if value.startswith("{{") and value.endswith(":int}}"):
            return int(values[value[2:-6]])
        for name, replacement in values.items():
            value = value.replace("{{" + name + "}}", str(replacement))
        return value
    return value


def build_document(request: HttpRequest) -> dict[str, Any]:
    """Return the OpenAPI document as it applies to this deployment.

    Args:
        request: The request; its origin becomes the document's only server.

    Returns:
        The filled-in document.
    """
    app_settings = get_settings()
    prefix = reverse("astrodash_api:openapi").rsplit("/", 1)[0]
    values = {
        "service_version": django_settings.APP_VERSION,
        "contract_version": contract.CONTRACT_VERSION,
        "server_url": request.build_absolute_uri(prefix),
        "rate_limit_per_minute": app_settings.api_rate_limit_per_minute,
        "max_concurrent": app_settings.api_max_concurrent,
        "upload_max_bytes": app_settings.api_upload_max_bytes,
        "code_descriptions": "; ".join(
            f"{code}: {text}"
            for code, text in sorted(contract.CODE_DESCRIPTIONS.items())
        ),
    }
    return _fill(copy.deepcopy(_template()), values)


@require_GET
def openapi_document(request: HttpRequest) -> JsonResponse:
    """Serve the deployment's OpenAPI document, without sign-in."""
    return JsonResponse(build_document(request))
