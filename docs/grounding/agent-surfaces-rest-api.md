# Grounding: AstroDash REST API as an agent surface

Extraction only. Quotes are verbatim; pointers are repo-relative.

## 1. Routes and write gating

`app/astrodash_project/urls.py:13`: `path("astrodash/api/v1/", include("astrodash.api_urls")),`

`app/astrodash/api_urls.py:7-22` routes: `analysis-options`, `template-statistics`,
`template-spectrum`, `line-list`, `line-list/elements`, `line-list/element/<str:element>`,
`line-list/filter`, `process`, `estimate-redshift`, `models/upload`, `models`,
`models/<uuid:model_id>`, `models/<uuid:model_id>/delete`, `models/<uuid:model_id>/update`,
`models/owner/<str:owner>`, `batch-process`.

Methods (decorators in `app/astrodash/views.py`):
- GET, not gated: `analysis_options` (:154), `template_statistics` (:161), `template_spectrum` (:168),
  `template_line_list` (:186), `line_list_elements` (:195), `line_list_element` (:207),
  `line_list_filter` (:219), `list_models` (:407), `get_model_info_view` (:430), `list_models_by_owner` (:474).
- POST, gated: `process_spectrum` (:240-243), `estimate_redshift` (:324-327),
  `upload_model` (:364-367), `batch_process` (:494-497).
- DELETE, gated: `delete_model` (:441-444). PUT, gated: `update_model` (:454-457).

`app/astrodash/views.py:36-38`:

    # Temporarily disable API write endpoints until IAM is implemented.
    # Set ASTRODASH_API_WRITES_ENABLED=true to re-enable.
    API_WRITES_ENABLED = os.getenv("ASTRODASH_API_WRITES_ENABLED", "false").lower() == "true"

`app/astrodash/views.py:45-49`: `if not API_WRITES_ENABLED:` returns
`JsonResponse({"error": "API write endpoints are temporarily disabled."}, status=403)`.

All POST views are `@csrf_exempt` (`views.py:240`, `:324`, `:364`, `:494`).

## 2. Authentication and permissions

`app/astrodash_project/settings.py:213-215`: `"DEFAULT_PERMISSION_CLASSES": [`
`f'rest_framework.permissions.{os.environ.get("API_AUTHENTICATION")}',`

The API views are plain Django function views: `app/astrodash/views.py:6` is
`from django.http import JsonResponse`; no `APIView`, `@api_view` or `permission_classes`
appears in `views.py`, and no API view has a login decorator.

`env/.env.default:37`: `API_AUTHENTICATION = AllowAny`.

`docs/plans/2026-11-20-0725-feat-usage-metrics-influxdb-plan.md:246`: "No login on any classify, batch or twins view; `API_AUTHENTICATION` is `AllowAny` in `../astrodash-k8s-gitops/apps/astrodash/values.yaml` with no per-environment override. The REST write routes are gated separately by `ASTRODASH_API_WRITES_ENABLED` ... which defaults to off and is set in neither environment."

## 3. Response and error shapes

`app/astrodash/views.py:54-55`:

    def _json_error(message: str, status: int = 400):
        return JsonResponse({"detail": message}, status=status)

Two shapes exist: `detail` (`_json_error`) and `error` (write gate, `views.py:46-49`;
`app/astrodash/core/model_access.py:425`). Exception classes with status codes:
`app/astrodash/core/exceptions.py:11-16` (base 400), `:73-76` (validation, 422), `:19-27` and `:46-49` (not found, 404).

Ambiguous designation, `app/astrodash/views.py:58-88`: returns `{"detail": exc.message,
"objects": [...]}`, each object carrying `designation`, `object_type`, `redshift`.
Docstring: "a list of bare names asks someone to pick between things they cannot tell apart."

`POST /process` success payload, `app/astrodash/views.py:285-293`: `spectrum`
(`x`, `y`, `redshift`), `classification`, `model_type`, `model_id`.

`docs/api/errors.md:10`: `{ "detail": "Human-readable error message" }`. Status sections:
400 (:29), 404 (:42), 409 (:56), 422 (:74), 429 (:86-95), 500 (:97), 502 (:111-120).

No calibration, caveat, refusal-code or provenance key exists in the `views.py` JSON.
`confidence` appears in docs only: `docs/api/endpoints/process-spectrum.md:82`
(`"confidence": 0.95,`) and `:273` "- **Confidence**: Probability score (0-1)".

`STRATEGY.md:19-22`: "AstroDash returns classifications that an agent or a researcher can act on with nothing to install. Each one carries a calibrated probability where the model has one and says plainly when it doesn't, and carries caveats, refusals and provenance under a contract shared with the other SCiMMA tools."

## 4. Versioning and OpenAPI

`docs/api/openapi.json:2-6`: `"openapi": "3.1.0"`, `"version": "1.0.0"`. Generation: none found; a repo grep for `openapi` in `*.py`, `*.sh`, `*.yml`, `*.yaml`, `*.toml` finds only tests.

Checks: `app/astrodash/tests/test_api_object_parameter.py:71` `OPENAPI_RELPATH = "docs/api/openapi.json"`;
`:81` `PROCESS_STATUSES = ("200", "400", "403", "404", "409", "422", "500", "502")`;
tests at `:203`, `:271`, `:286`. No test compares `openapi.json` paths to `api_urls.py`.

## 5. Tests touching the API

- `/process` is named in `test_configuration_errors.py`, `test_classifier_parity.py`, `test_api_object_parameter.py`.
- No test names these route strings: `analysis-options`, `template-*`, `line-list*`,
  `estimate-redshift`, `models*`, `batch-process`. `test_api_model_type.py` drives the
  batch and process views with `views.API_WRITES_ENABLED` patched on (`:12-13`).
- `test_api_model_type.py`: `test_omitted_model_type_returns_400` (:162),
  `test_gated_rejection_is_indistinguishable_from_unknown` (:228),
  `test_unlisted_ungated_model_remains_resolvable` (:248), `test_valid_dash_reaches_batch_service` (:383).
- `test_api_object_parameter.py`: `test_by_name_failure_returns_the_json_error_envelope` (:217),
  `test_ambiguous_designation_returns_the_matching_objects` (:234), `test_retired_parameter_is_not_accepted` (:300).

## 6. Usage-metrics `surface` tag

`app/astrodash/core/usage/events.py:44-45`: `SURFACE_UI = "ui"`, `SURFACE_API = "api"`.
`events.py:137`: `"surface": surface,`.
`events.py:145`: `visitor_id = consent.verified_visitor_id(request) if surface == SURFACE_UI else None`.

API call sites: `app/astrodash/views.py:298` (process), `:530` (batch).
UI call sites: `app/astrodash/ui_views.py:1690`, `:1904`.
No event is recorded by `estimate_redshift`, `upload_model`, model CRUD, template or line-list routes.

Same word, different meaning: `app/astrodash/surfaces.py:68-77` and
`app/astrodash/infrastructure/ml/model_registry/_model_definition.py:34-35` define
`SURFACE_CLASSIFICATION` and `SURFACE_DASH_TWINS` as model result surfaces.

## 7. Batch and sync behavior

`app/astrodash/views.py:520`: `results = async_to_sync(service.process_batch)(`.
`app/astrodash/domain/services/batch_processing_service.py:187`: `max_concurrency = min(8, len(entries))` (same at :241).
`views.py:508`: "Provide either zip_file or files, not both"; `views.py:510`: "No files provided".
`docs/api/endpoints/batch-process.md:118`: "- 400: Must provide either `zip_file` or `files`"; `:121` `{ "detail": "Must provide either zip_file or files parameter." }`.
Path drift: `docs/api/endpoints/batch-process.md:8` `POST /api/v1/batch-process`; `docs/api/endpoints/models.md:8` `POST /api/v1/upload-model` (code: `models/upload`).
No file-count or byte cap was found in the batch view or service.

## 8. Rate limits: documented vs wired

`docs/api/security.md:7`: "The API enforces rate limiting to prevent abuse and ensure fair usage."
`docs/api/security.md:11-13`: "**Default**: 600 requests per minute per IP address", "**Burst**: Up to 100 requests in a single minute window", "**Scope**: Per-IP basis (not per-endpoint)".
`app/astrodash/config/settings.py:63-64`: `rate_limit_requests_per_minute: int = Field(600)`.
`app/astrodash/core/middleware.py:58`: `class RateLimitingMiddleware(BaseHTTPMiddleware):`, registered only inside `setup_middleware` (`:332`).
`app/astrodash/middleware.py:3-4`: "``core/middleware.py`` is Starlette/FastAPI code left from the pre-Django layout and has no caller; this module is the Django one."
`app/astrodash_project/settings.py:97-112` (Django `MIDDLEWARE`): no rate limiter listed.
`docs/plans/2026-12-01-1341-feat-pr87-twins-uploads-readiness-plan.md:109`: "No request rate limit runs today: the limiter in the app's core middleware module is unwired code from before the move to Django, and the ingress sets none."

## 9. Agent, MCP, Crossmatch, SELDON, Blast mentions

- `STRATEGY.md:50-51`: "split into web, REST API and agent (MCP); InfluxDB usage events (`surface` tag; no MCP surface yet)".
- `STRATEGY.md:42`: "classification from photometry belongs to SELDON and the brokers."
- `STRATEGY.md:66-70` ("### Agent surfaces"): "How the primary user's agent reaches AstroDash: the MCP server, the REST API, the tool contract shared with Crossmatch and SELDON, sign-in for heavier tools, integrations such as Blast, and handling an agent's batch of spectra without tying up the web service."
- Crossmatch: only `STRATEGY.md:69`. "MCP": `STRATEGY.md` only. "tool contract": `STRATEGY.md:69` only.

## 10. Plans with API-contract statements

`docs/plans/2026-07-15-002-refactor-rest-model-registry-contract-plan.md`:
- :14 "**Objective:** Close the gap between the classifier model registry and the REST API so that adding or removing a model from the registry is reflected in the API's accepted `modelType` values, with no edits to the endpoint code."
- :39 "**KD2. `modelType` is required; the API keeps no implicit default.** When `model_id` is absent, an omitted `modelType` returns `400`."
- :53 (R8): "The published API contract is updated ... `docs/api/openapi.json` ... document the `400` on unknown or retired `modelType`."

`docs/plans/2026-08-11-001-feat-registry-driven-model-surface-plan.md:240` (non-goal): "Per-visitor identity, audit logging, and rate limiting on gated models. The credential is shared by design, because the intended visitor is anonymous."

`docs/plans/2026-10-07-0614-feat-spectrum-by-name-wiserep-plan.md:196` (deferred): "Enabling the REST write endpoints. `app/astrodash/views.py:36` defaults `API_WRITES_ENABLED` to false and the variable is absent from the deployment values ..."

`docs/plans/2026-10-16-0734-feat-retire-transformer-model-plan.md:204`: "Keep `openapi.json` valid JSON, and edit only the description strings."

## 11. docs/solutions and existing grounding

- `docs/solutions/`: two `workflow-issues/` entries, neither about the API.
- `docs/grounding/usage-metrics-influxdb.md` already exists (cites the REST settings and `API_AUTHENTICATION`).
