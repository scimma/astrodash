from __future__ import annotations

import uuid
from functools import wraps
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET
from asgiref.sync import async_to_sync
from pydantic import ValidationError
from pydantic_settings.sources import SettingsError
from astrodash.api import contract
from astrodash.api.contract import ApiError, error_response
from astrodash.api.guard import classification_guard
from astrodash.api.projection import project_classification
from astrodash.config.logging import get_logger
from astrodash.core.usage import events as usage_events
from astrodash.core.exceptions import (
    AppException,
    TemplateNotFoundException,
    ElementNotFoundException,
    LineListNotFoundException,
)
from astrodash.infrastructure.ml.model_registry import get_definition
from astrodash.services import (
    get_template_analysis_service,
    get_line_list_service,
    get_spectrum_processing_service,
    get_spectrum_service,
    get_classification_service,
    get_model_service,
    get_redshift_service,
)
from astrodash.shared.utils.helpers import sanitize_for_json

logger = get_logger(__name__)

def _json_error(message: str, status: int = 400):
    return JsonResponse({"detail": message}, status=status)


def contract_methods(methods: list[str]):
    """Allow only ``methods`` on a contract route, refusing others in its shape.

    Args:
        methods: The HTTP methods the route answers.

    Returns:
        A view decorator.
    """

    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if request.method not in methods:
                response = error_response(
                    ApiError(
                        contract.METHOD_NOT_ALLOWED,
                        f"This path answers {', '.join(methods)} only.",
                        status=405,
                    )
                )
                response["Allow"] = ", ".join(methods)
                return response
            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator


def _sign_in_required(action: str) -> JsonResponse:
    """The refusal for a model-management call while sign-in does not exist."""
    return error_response(
        ApiError(
            contract.SIGN_IN_REQUIRED,
            f"{action} needs a signed-in account, which this service does not "
            "offer yet.",
            status=401,
        )
    )


def _contract_failure(exc: Exception) -> JsonResponse:
    """Answer a failure in the contract shape, except a settings failure.

    A settings failure carries the rejected value, which can be a credential,
    so it is left to ``ConfigurationErrorMiddleware``, which logs only the
    field names.

    Args:
        exc: The exception the view raised.

    Returns:
        The contract error response.

    Raises:
        ValidationError: A settings failure, re-raised unchanged.
        SettingsError: A settings failure, re-raised unchanged.
    """
    if isinstance(exc, (ValidationError, SettingsError)):
        raise exc
    return error_response(contract.from_exception(exc))


def contract_failures(view_func):
    """Answer any failure of ``view_func`` in the contract shape."""

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        try:
            return view_func(request, *args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - every failure answers in the contract
            return _contract_failure(exc)

    return wrapper


def api_not_found(request, path: str = ""):
    """Answer an unknown path under the API prefix in the contract shape."""
    return error_response(
        ApiError(contract.NOT_FOUND, "No API route answers this path.", status=404)
    )


def _resolve_model_type(params: dict, model_id: str | None) -> str:
    """Resolve the effective model type for a classification request.

    The model registry is the single source of truth: a client-supplied
    ``modelType`` is accepted only when it names an active built-in definition.
    A present ``model_id`` takes precedence and routes to the user-uploaded
    path without consulting the registry (mirroring the factory precedence).

    A model that requires the shared credential is refused outright: the REST
    API offers no way to present that credential, so a gated model is never
    reachable here. The refusal is deliberately identical to the unknown-model
    refusal, so the endpoint cannot be used to enumerate unreleased models.

    Listing is not consulted: it is presentation only, so an unlisted model
    that requires no credential stays resolvable by anyone who names it.

    Args:
        params: Parsed request params; ``modelType`` is read from here.
        model_id: The user-uploaded model id, if any. When truthy it wins.

    Returns:
        The resolved model type: ``"user_uploaded"`` when ``model_id`` is
        present, otherwise the active built-in id supplied as ``modelType``.

    Raises:
        ApiError: ``invalid_parameter`` naming ``params.modelType`` when,
            absent a ``model_id``, ``modelType`` is omitted/empty, names no
            registry definition, names a definition requiring a credential, or
            names a retired (inactive) definition.
    """
    if model_id:
        return "user_uploaded"

    model_type = params.get("modelType")
    if not model_type:
        raise ApiError(
            contract.INVALID_PARAMETER,
            "modelType is required.",
            status=400,
            param="params.modelType",
        )

    definition = get_definition(model_type)
    # A gated model is checked before the status check, so a gated model that
    # is also retired still answers with the unknown-model refusal.
    if definition is None or definition.requires_credential:
        raise ApiError(
            contract.INVALID_PARAMETER,
            f"Unknown model type: {model_type}.",
            status=400,
            param="params.modelType",
        )
    if not definition.is_active:
        raise ApiError(
            contract.INVALID_PARAMETER,
            f"Model type {model_type} is not available.",
            status=400,
            param="params.modelType",
        )
    return model_type


@require_GET
def analysis_options(request):
    service = get_template_analysis_service()
    result = async_to_sync(service.get_analysis_options)()
    return JsonResponse(result)


@require_GET
def template_statistics(request):
    service = get_template_analysis_service()
    result = async_to_sync(service.get_template_statistics)()
    return JsonResponse(result)


@require_GET
def template_spectrum(request):
    sn_type = request.GET.get("sn_type", "Ia")
    age_bin = request.GET.get("age_bin", "2 to 6")
    try:
        variant_index = int(request.GET.get("variant_index", "0"))
    except (TypeError, ValueError):
        variant_index = 0
    service = get_template_analysis_service()
    try:
        wave, flux = service.template_handler.get_template_spectrum(
            sn_type, age_bin, variant_index=variant_index
        )
        return JsonResponse({"x": wave.tolist(), "y": flux.tolist()})
    except TemplateNotFoundException as exc:
        return _json_error(exc.message, status=exc.status_code)


@require_GET
def template_line_list(request):
    service = get_line_list_service()
    try:
        return JsonResponse(service.get_line_list())
    except AppException as exc:
        return _json_error(exc.message, status=exc.status_code)


@require_GET
def line_list_elements(request):
    try:
        service = get_line_list_service()
        return JsonResponse({"elements": service.get_available_elements()})
    except LineListNotFoundException as exc:
        return _json_error(exc.message, status=exc.status_code)
    except Exception as e:
        logger.exception("line_list_elements failed")
        return _json_error(str(e), status=500)


@require_GET
def line_list_element(request, element: str):
    service = get_line_list_service()
    try:
        return JsonResponse({
            "element": element,
            "wavelengths": service.get_element_wavelengths(element)
        })
    except ElementNotFoundException as exc:
        return _json_error(exc.message, status=exc.status_code)


@require_GET
def line_list_filter(request):
    try:
        min_wave = float(request.GET.get("min_wavelength"))
        max_wave = float(request.GET.get("max_wavelength"))
    except (TypeError, ValueError):
        return _json_error("min_wavelength and max_wavelength query params are required", status=400)

    if min_wave > max_wave:
        return _json_error("Minimum wavelength must be <= maximum wavelength")

    service = get_line_list_service()
    filtered = service.filter_wavelengths_by_range(min_wave, max_wave)
    return JsonResponse({
        "min_wavelength": min_wave,
        "max_wavelength": max_wave,
        "elements": filtered,
        "count": len(filtered),
    })


@csrf_exempt
@contract_methods(["POST"])
@classification_guard
@contract_failures
def process_spectrum(request):
    """Classify one spectrum."""
    params = contract.parse_classify_params(request.POST.get("params"))
    model_id = request.POST.get("model_id")
    if model_id:
        try:
            model_id = str(uuid.UUID(model_id))
        except ValueError:
            raise ApiError(
                contract.INVALID_PARAMETER,
                "model_id must be a model id (a UUID).",
                status=400,
                param="model_id",
            ) from None
    uploaded_file = request.FILES.get("file")
    model_type = _resolve_model_type(params, model_id)
    object_name = params.get("objectName")

    spectrum_service = get_spectrum_service()
    processing_service = get_spectrum_processing_service()
    classification_service = get_classification_service()

    spectrum = async_to_sync(spectrum_service.get_spectrum_data)(
        file=uploaded_file,
        object_name=object_name,
    )
    processed = async_to_sync(processing_service.process_spectrum_with_params)(
        spectrum=spectrum,
        params=params,
    )
    classification = async_to_sync(classification_service.classify_spectrum)(
        spectrum=processed,
        model_type=model_type,
        user_model_id=model_id,
        params=params,
    )

    payload = {
        "spectrum": {
            "x": processed.x,
            "y": processed.y,
            "redshift": processed.redshift,
        },
        "classification": project_classification(
            sanitize_for_json(classification.results), classification.model_type
        ),
        "model_type": classification.model_type,
        "model_id": model_id,
    }
    response = JsonResponse(payload)
    usage_events.record_classification(
        request,
        surface=usage_events.SURFACE_API,
        model_type=classification.model_type,
        model_id=model_id,
        source=(
            usage_events.SOURCE_UPLOAD if uploaded_file else usage_events.SOURCE_BY_NAME
        ),
        batch=False,
        submitted=usage_events.api_parameter_fields(params),
        designation=(
            None if uploaded_file else getattr(spectrum, "object_designation", None)
        ),
        filename=getattr(uploaded_file, "name", None),
    )
    return response


@csrf_exempt
@contract_methods(["POST"])
@classification_guard
@contract_failures
def estimate_redshift(request):
    """Estimate one spectrum's redshift."""
    file_obj = request.FILES.get("file")
    sn_type = request.POST.get("sn_type")
    age_bin = request.POST.get("age_bin")

    for name, value in (("file", file_obj), ("sn_type", sn_type), ("age_bin", age_bin)):
        if not value:
            raise ApiError(
                contract.INVALID_PARAMETER,
                f"{name} is required.",
                status=400,
                param=name,
            )

    try:
        contents = file_obj.read().decode("utf-8")
    except UnicodeDecodeError:
        raise ApiError(
            contract.INVALID_SPECTRUM,
            "The uploaded file must be UTF-8 encoded text.",
            status=422,
            param="file",
        ) from None

    x_vals, y_vals = [], []
    for raw in contents.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.replace(",", " ").split()
        if len(parts) < 2:
            continue
        try:
            x_vals.append(float(parts[0]))
            y_vals.append(float(parts[1]))
        except ValueError:
            continue

    if not x_vals or not y_vals:
        raise ApiError(
            contract.INVALID_SPECTRUM,
            "No valid spectrum data found in the file.",
            status=422,
            param="file",
        )

    redshift_service = get_redshift_service()
    result = async_to_sync(redshift_service.estimate_redshift_from_spectrum)(
        x_vals, y_vals, sn_type, age_bin, model_type="dash"
    )
    outcome = result.pop("outcome", None)
    if outcome == "no_templates":
        raise ApiError(
            contract.INVALID_PARAMETER,
            "No DASH templates exist for this sn_type and age_bin; see "
            "/analysis-options for the valid values.",
            status=400,
            param="sn_type",
        )
    if outcome == "error":
        raise ApiError(contract.INTERNAL_ERROR, contract.INTERNAL_MESSAGE, status=500)
    if result.get("estimated_redshift") is None:
        raise ApiError(
            contract.REDSHIFT_NOT_ESTIMATED,
            "No redshift could be estimated for this spectrum, type and age.",
            status=422,
        )
    return JsonResponse(sanitize_for_json(result))


@csrf_exempt
@contract_methods(["POST"])
def upload_model(request):
    return _sign_in_required("Uploading a model")


@require_GET
def list_models(request):
    service = get_model_service()
    models = async_to_sync(service.list_models)()
    payload = []
    for model in models:
        try:
            info = service.get_model_info(model.id)
        except Exception:  # noqa: BLE001
            info = {}
        payload.append({
            "id": model.id,
            "name": model.name,
            "owner": model.owner,
            "description": model.description,
            "model_filename": model.name,
            "class_mapping": info.get("class_mapping"),
            "input_shape": info.get("input_shape"),
            "meta": model.meta,
        })
    return JsonResponse(payload, safe=False)


@require_GET
def get_model_info_view(request, model_id: str):
    model_id = str(model_id)
    service = get_model_service()
    try:
        info = service.get_model_info(model_id)
        return JsonResponse(sanitize_for_json(info))
    except AppException as exc:
        return _json_error(exc.message, status=exc.status_code)


@csrf_exempt
@contract_methods(["DELETE"])
def delete_model(request, model_id: str):
    return _sign_in_required("Deleting a model")


@csrf_exempt
@contract_methods(["PUT"])
def update_model(request, model_id: str):
    return _sign_in_required("Updating a model")


@require_GET
def list_models_by_owner(request, owner: str):
    service = get_model_service()
    try:
        models = async_to_sync(service.list_models_by_owner)(owner)
        payload = [
            {
                "id": model.id,
                "name": model.name,
                "owner": model.owner,
                "description": model.description,
                "meta": model.meta,
            }
            for model in models
        ]
        return JsonResponse(payload, safe=False)
    except AppException as exc:
        return _json_error(exc.message, status=exc.status_code)


@csrf_exempt
@contract_methods(["POST"])
def batch_process(request):
    """Refuse batch submission until batches run off the request thread."""
    return error_response(
        ApiError(
            contract.NOT_AVAILABLE,
            "Batch classification over the API is not available yet; classify "
            "spectra one at a time with /process.",
            status=403,
        )
    )
