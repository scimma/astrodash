# Grounding: usage metrics to an external InfluxDB (AstroDash web)

Extraction only. Quotes are verbatim except that em dashes in source are written as `--`.
Pointers are `file:line`. `app/...` is relative to the astrodash repo; `gitops/...` is
relative to astrodash-k8s-gitops. Secret values are not copied; key names only.

## 1. Existing metrics, request logging, and client identity

- `app/astrodash/core/monitoring.py:12-13` `class MetricsCollector:` / `"""Collect and track application metrics."""`
- `monitoring.py:21` `def record_request(self, endpoint: str, method: str, status_code: int, response_time: float):`
  keeps in-memory counters: `self.request_counts[key] += 1` (:24); keeps last 1000 times per endpoint (:31-33).
- `monitoring.py:67` `metrics = MetricsCollector()` (module singleton).
- `monitoring.py:104-106` `def log_performance_metrics(endpoint: str, method: str, status_code: int, response_time: float):` body `metrics.record_request(endpoint, method, status_code, response_time)`.
- Callers of `log_performance_metrics` or `record_request`: not found outside `monitoring.py` (grep `log_performance_metrics|record_request|from astrodash.core.monitoring`, excluding tests).
- `monitoring.py:92` `health_status["metrics"] = metrics.get_metrics()` -- the enclosing function's callers were not traced.
- `app/astrodash/core/middleware.py:145-146` `class RequestLoggingMiddleware(BaseHTTPMiddleware):` / `"""Enhanced request logging with security considerations."""`
- `core/middleware.py:155-163` logs `client_ip` and `user_agent` per request:
  `logger.info(f"Request {request_id}: {request.method} {sanitized_path} " f"from {client_ip} (UA: {user_agent[:100]})")`
- `core/middleware.py:190-201` `_get_client_ip`: first `X-Forwarded-For` entry (`return forwarded_for.split(",")[0].strip()`, :192-194), then `X-Real-IP` (:196-198), then `request.client.host` (:200-201).
- `core/middleware.py:332` `def setup_middleware(app):`; `:394` `app.add_middleware(RequestLoggingMiddleware)`. Caller of `setup_middleware`: not found (only its definition).
- Django middleware list, `app/astrodash_project/settings.py:98-111`: includes `"django.contrib.sessions.middleware.SessionMiddleware"` (:102), `"django.contrib.auth.middleware.AuthenticationMiddleware"` (:105), `"silk.middleware.SilkyMiddleware"` (:108), `"astrodash.middleware.ConfigurationErrorMiddleware"` (:111). No request-logging or IP middleware in that list.
- `app/astrodash/middleware.py` defines `StaticAndTwinsBundleMiddleware` (:27) and `ConfigurationErrorMiddleware` (:74); no IP, User-Agent or request logging found in it.
- Literal `REMOTE_ADDR`, `HTTP_X_FORWARDED_FOR`, `HTTP_USER_AGENT`, `request.META`: not found in `app/` (grep). `X-Forwarded-For` appears only in `core/middleware.py` (:96, :192, :296).
- Silk: `settings.py:50-53` `SILKY_PYTHON_PROFILER = (` ... `SILKY_INTERCEPT_PERCENT = int(os.environ.get("SILKY_INTERCEPT_PERCENT", "0"))`; `settings.py:94` `"silk",  # Django Silk profiler`. Silk's recording behaviour beyond these settings was not read.
- Docs claim, `docs/api/security.md:53`: `- **IP Detection**: Supports proxy headers (X-Forwarded-For, X-Real-IP)` (describes `core/middleware.py`).

## 2. Entry points

- `app/astrodash/urls.py:19-26` (UI):
  `path("classify/", ui_views.classify, name="classify"),` /
  `path("batch/", ui_views.batch_process, name="batch_process_ui"),` /
  `path("twins/", ui_views.spectral_twins, name="spectral_twins"),` /
  `path("classify/twins/", ui_views.dash_twins, name="dash_twins"),` /
  `path("classify/twins/data/", ui_views.dash_twins_data, name="dash_twins_data"),` /
  `path("classify/twins/search/", ui_views.twins_search, name="twins_search"),`
- `app/astrodash/api_urls.py:14` `path("process", views.process_spectrum, name="process_spectrum"),`
- `api_urls.py:22` `path("batch-process", views.batch_process, name="batch_process"),`
- Classify, `app/astrodash/ui_views.py:964` `def classify(request):` / docstring `"""Handles spectrum classification via the UI."""` (:965-967).
  Final return, `ui_views.py:1589` `return render(request, 'astrodash/classify.html', context)`; other renders of the same template at :1179 and :1340.
- Classify by-name branch, `ui_views.py:1530-1534`: `except AppException as e:` / `if not by_name_lookup:` / ... / `else:` / `refusal = _by_name_refusal(e)`. Where `by_name_lookup` is set: not read.
- `ui_views.py:898` `def _by_name_refusal(error: AppException) -> dict:`.
- Session write on a classify result: `ui_views.py:1109` `request.session['classify_results'] = formatted_results`.
- Batch UI, `ui_views.py:1592` `def batch_process(request):`; success return `ui_views.py:1720` `return render(request, 'astrodash/batch.html', context)`.
- Twins: `ui_views.py:203` `def spectral_twins(request):`; `:275` `def dash_twins(request):` (returns `render(request, "astrodash/explorer/dash_twins.html")` at :284); `:288` `def dash_twins_data(request):`.
- Twins search, `ui_views.py:308` `def twins_search(request):`; docstring :311-312 `(set after classifying a spectrum with DASH). Returns JSON with query_umap,`
  no-embedding refusal at :320-321 (`if not embedding or not isinstance(embedding, list) or len(embedding) != 1024:` / `return JsonResponse(`);
  success return `ui_views.py:341` `return JsonResponse(data)`; error return :344 `return JsonResponse({'error': str(e)}, status=500)`.
  Session read at :335: `if request.session.get('classify_processed'):`.
- API process, `app/astrodash/views.py:240-242` `@require_http_methods(["POST"])` / `@api_writes_required` / `def process_spectrum(request):`.
  Success: `views.py:288-294` payload includes `"model_type": classification.model_type,` and `"model_id": model_id,`; `views.py:294` `return JsonResponse(payload)`.
- API process persistence, `views.py:262-269`: `spectrum = async_to_sync(spectrum_service.get_spectrum_data)(` ... `async_to_sync(spectrum_service.save_spectrum)(spectrum)` (:268) inside `try:`; `except Exception as exc:  # noqa: BLE001 - best effort persistence` (:269).
- API batch, `views.py:476-478` decorators then `def batch_process(request):`; success `views.py:507` `return JsonResponse(sanitize_for_json(results))`.
- Unauthenticated access in the UI: `ui_views.py:532` `owner=request.user.username if request.user.is_authenticated else None,` is the only `is_authenticated` check found in `app/`.

## 3. What is persisted per classification

- `app/astrodash/models.py:22-29` docstring: `"""Persisted snapshot of a processed spectrum.` / `A row is identified upstream by ``object_designation`` together with ``source_spectrum_id``: one object may have several retained epochs ...`` / `` ``created_at`` doubles as the time the spectrum was retrieved from its source.``
- `models.py:31-44` `SpectrumRecord` fields: `id` CharField PK max 64 (:31-33); `object_designation` CharField db_index (:34-36); `source_name` (:37); `source_spectrum_id` (:38); `file_name` (:39); `x` JSONField (:40); `y` JSONField (:41); `redshift` FloatField (:42); `meta` JSONField (:43); `created_at` DateTimeField default `timezone.now` (:44). No user, session, IP or User-Agent field.
- `models.py:63-69` `UserModelRecord`; `owner = models.CharField(max_length=255, blank=True, null=True, db_index=True)` (:69).
- `models.py:81-93` `SpectrumCandidateSetRecord` (`normalized_name` PK :91, `candidates` JSONField :92, `resolved_at` :93).
- SpectrumRecord write: `app/astrodash/infrastructure/django_repositories.py:100` `SpectrumRecord.objects.update_or_create(id=spectrum.id, defaults=defaults)`; keyed variant at :108.
- Who calls `save_spectrum`: `views.py:268` only (grep). The UI classify path has no `save_spectrum` call found; UI results go to the session (`ui_views.py:1109`).
- SQLAlchemy parallel models, `app/astrodash/infrastructure/database/models.py:8-31`: `class UserModelDB(Base):`, `class SpectrumDB(Base):` (`osc_ref`, `file_name`, `x`, `y`, `redshift`, `meta`, `created_at`).
- Event, usage, analytics or visit model: not found (grep for classes named `*Event`, `*Usage`, `*Analytics`, `*Visit`).

## 4. Authentication and identity state

- `app/astrodash_project/settings.py:165-168` `AUTHENTICATION_BACKENDS = (` / `'django.contrib.auth.backends.ModelBackend',` / `'astrodash_project.auth_backend.CustomOIDCAuthenticationBackend',` / `)`.
- `settings.py:212-215` `REST_FRAMEWORK = {` / `"DEFAULT_PERMISSION_CLASSES": [` / `f'rest_framework.permissions.{os.environ.get("API_AUTHENTICATION")}',`
- Gitops `apps/astrodash/values.yaml:75` `API_AUTHENTICATION: "AllowAny"` (in the `config:` block at :66). Not overridden in `values-dev.yaml` or `values-prod.yaml`.
- OIDC, `settings.py:220-225`: `OIDC_RP_CLIENT_ID = os.environ.get("OIDC_CLIENT_ID", "")`, `OIDC_RP_CLIENT_SECRET = os.environ.get("OIDC_CLIENT_SECRET", "")`, `OIDC_RP_SCOPES = "openid profile email"`, plus `OIDC_OP_*_ENDPOINT` env reads.
- `settings.py:234-235` `LOGIN_URL = '/oidc/authenticate'` / `LOGIN_REDIRECT_URL = "/astrodash/"`.
- Cookies, `settings.py:69` `CSRF_COOKIE_SECURE = True`; `settings.py:73` `SESSION_COOKIE_SECURE = True`; comment `:70-72`: "The session cookie can now carry authorization -- a session scoped to a gated model -- and not merely a model preference".
- Pydantic settings, `app/astrodash/config/settings.py:76-78`: `session_cookie_secure: bool = Field(True)`, `session_cookie_httponly: bool = Field(True)`, `session_cookie_samesite: str = Field("strict")`. Whether these are copied into Django settings was not checked.
- `SESSION_ENGINE` and `SESSION_COOKIE_AGE`: not set in `settings.py` (grep). `docs/plans/2026-10-16-0734-feat-retire-transformer-model-plan.md:77`: "`SESSION_COOKIE_AGE` is unset, so Django's two-week default applies".
- `docs/plans/2026-08-11-001-feat-registry-driven-model-surface-plan.md:680` table cell: "Sessions are database-backed and nothing runs Django's expired-session cleanup in either repo".
- Cache, `settings.py:203-207` `CACHES = {` / `'default': {` / `"BACKEND": "django.core.cache.backends.redis.RedisCache",`.
- `app/users/` contains `apps.py`, `context_processors.py`, `urls.py`, `templates/`, `tests/`; no `models.py` found.
- Not found in `app/astrodash`, `app/users`, `app/astrodash_project` (grep): `login_required`, `IsAuthenticated`, `throttle`, `THROTTLE`, `api_key`, `API_KEY`. Login-gating of classify, batch or twins views: not found.

## 5. Proxy chain

- `nginx/default.conf:25-31` (also `default_slim.conf`):
  `location /oidc {` / `proxy_pass http://app/oidc;` / `# Set proxy_set_header Host so that the OIDC callback will look like` / `proxy_set_header Host $host:4000 ;` / `}`.
  Only `proxy_set_header` in the file (grep). No `X-Forwarded-For`, `X-Real-IP` or `X-Forwarded-Proto` set in nginx config.
- `app/astrodash_project/settings.py:245-251`: `# Our django backend is deployed behind nginx/gunicorn. By default Django ignores` / `# the X-FORWARDED request headers generated.` / `USE_X_FORWARDED_HOST = True` (:250) / `SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')` (:251).
- Gitops `apps/astrodash/templates/ingress.yaml:13-21`: `tls:` / `- hosts:` / `- {{ .Values.ingress.host }}` / `secretName: ...-tls`; `- host: {{ .Values.ingress.host }}` (:21).
- Gitops `templates/ingress-legacy.yaml:10` `traefik.ingress.kubernetes.io/router.middlewares: {{ .Values.namespace }}-{{ include "astrodash.fullname" . }}-legacy-redirect@kubernetescrd`.
- Gitops `templates/middleware-redirect.yaml:10` `replacement: "https://{{ .Values.ingress.host }}/astrodash/"`.
- Gitops `templates/networkpolicy.yaml:55-62`: web port admitted from `kubernetes.io/metadata.name: traefik` namespace (`- namespaceSelector:` / `matchLabels:`).
- Not found in gitops repo (grep `forwardedHeaders|trustedIPs|X-Forwarded|forwarded` over `*.yaml` and `*.md`): any Traefik forwarded-header or trusted-IP configuration.

## 6. Pod env vars and secrets (names only)

- `gitops/apps/astrodash/templates/deployment-app.yaml:84-88` (web container): `envFrom:` / `- configMapRef:` / `name: {{ include "astrodash.fullname" . }}-config` / `- secretRef:` / `name: {{ include "astrodash.fullname" . }}-secrets`. Same pattern in init containers at :42-46 and :61-65.
- `deployment-app.yaml:95-96` `- name: APP_VERSION` / `value: {{ .Values.image.tag | quote }}`.
- `gitops/apps/astrodash/values.yaml:66-78` `config:` block, non-secret keys: `DJANGO_DEBUG: "false"` (:67), `API_AUTHENTICATION: "AllowAny"` (:75), `FORCE_INITIALIZATION: "true"` (:77), `ASTRODASH_DATA_DIR: "/mnt/astrodash-data"` (:78).
- `gitops/apps/astrodash/values-dev.yaml` `config:` keys not in prod: `ASTRODASH_MODEL_GATE_LINK_TTL_SECONDS: "1209600"` (:21), `ASTRODASH_MODEL_GATE_LINK_BASE_URL: "https://astrodash-dev.scimma.org"` (:22), `OMP_NUM_THREADS: "1"` (:25).
- Keys present in both dev and prod with different values: `DJANGO_ALLOWED_HOSTS`, `DJANGO_HOSTNAMES`, `ASTRO_DASH_CORS_ALLOWED_ORIGINS`, `ingress.host`, `image.tag` (`values-dev.yaml` and `values-prod.yaml`).
- SealedSecret key names, `gitops/apps/astrodash/templates/sealedsecret-dev.yaml`: `DB_PASS`, `DJANGO_SUPERUSER_PASSWORD` (:13), `SECRET_KEY`, `ASTRODASH_MODEL_GATE_CREDENTIAL` (:15).
- SealedSecret key names, `sealedsecret-prod.yaml`: `DB_PASS`, `DJANGO_SUPERUSER_PASSWORD` (:13), `SECRET_KEY`.
- Both use `sealedsecrets.bitnami.com/namespace-wide: "true"`. SealedSecret `metadata.name` was not read.
- ExternalSecret: not found in `gitops/apps/astrodash`.
- Monitoring app exists: `gitops/apps/monitoring/values.yaml:194-195` `# URL comes from the alertmanager-heartbeat SealedSecret (key: url), which must` / `# be resealed for the cluster before enabling.` Its SealedSecrets are for alertmanager SMTP and heartbeat; no Influx or metrics-sink keys found.
- `influx` (case-insensitive) in either repo, excluding `.git`: not found.

## 7. Privacy policy, terms, cookie notice, acknowledgement

- `app/astrodash/templates/astrodash/base_site.html:166` `<footer class="py-3">`; `:199` "This project is supported by National Science Foundation grants" followed by links OAC-1841625, OAC-1934752, OAC-2311355, AST-2432428, and: "Any opinions, findings and conclusions or recommendations expressed in this material are those of the author(s) and do not necessarily reflect the views of the National Science Foundation."
- `CHANGELOG.md:24` `- NSF grant acknowledgement text in footer with linked grant numbers.`
- `README.md:66` `## Acknowledgements`; `docs/acknowledgements/software.md:4` "please acknowledge the following projects."
- Privacy policy, terms of use, cookie notice or banner, consent text, analytics snippet (gtag, matomo, google analytics): not found in `app/*/templates` or `docs/` (grep, case-insensitive).

## 8. Key metrics in STRATEGY.md and planning docs

- `STRATEGY.md:31-48` (verbatim bullets, em dashes as `--`):
  `## Key metrics`
  `- **Weekly active astronomers** -- distinct astronomers using the tool in a` / `  rolling 7-day window`
  `- **Single-spectrum completion rate** -- fraction of upload attempts that` / `  produce a classification the user accepts`
  `- **By-name completion rate** - fraction of by-name lookup attempts that` / `  produce a classification the user accepts. Tracked separately from the` / `  single-spectrum completion rate, whose denominator stays upload attempts, so` / `  the two series remain comparable and show whether starting from a` / `  designation converts better than starting from a file`
  `- **Time from upload to result** -- median seconds from upload submission to` / `  a returned classification for a single spectrum`
  `- **Returning astronomers** -- fraction of weekly actives who were also active` / `  in a prior week`
  `- **Citations in published papers** -- quarterly count of peer-reviewed papers` / `  citing AstroDash for a classification`
- `docs/plans/2026-03-15-001-feat-kubernetes-gitops-deployment-plan.md:594` `- Monitoring stack (Prometheus + Grafana)` (list context not read).
- Grep for `usage|metric|influx|unique user|funding` across `docs/brainstorms/` and `docs/plans/`: no file mentions InfluxDB; the matches are in unrelated plans (version source of truth, local dev, DAEP twins, WISeREP).

## 9. Python dependencies (app/requirements.txt)

- `app/requirements.txt:3` `fastapi>=0.115.0`
- `:5` `psutil>=5.9.0`
- `:6` `requests>=2.31.0`
- `:17` `django-silk==5.4.3`
- `:21` `gunicorn==23.0.0`
- `:22` `minio==7.2.15`
- `:23` `mozilla-django-oidc==4.0.1`
- `:27` `redis==7.0.1`
- Not found in `app/requirements.txt` or in `*.txt`/`*.py` across the repo: influx (influxdb-client, influxdb3), prometheus, statsd, opentelemetry, GeoIP (geoip2, maxminddb), user-agent parsing (ua-parser, user-agents).

## 10. Off-request dispatch seam (infrastructure/db_threads.py)

- `app/astrodash/infrastructure/db_threads.py:16-18` `* :func:`run_db_work` runs work that reaches the database and closes that` / `  thread's connections when it finishes.` / `* :func:`run_non_db_work` runs work the caller declares reaches no database.`
- `db_threads.py:21-22` "The declaration is the only evidence that work is non-database, and no syntactic check can confirm it, so :func:`run_non_db_work` verifies it"
- `db_threads.py:26-28` "When in doubt, choose :func:`run_db_work`: work that reaches the database on only one branch, or through a queryset evaluated later, is database work"
- `db_threads.py:107` `async def run_db_work(work: Callable[..., T], *args: Any, **kwargs: Any) -> T:`
  docstring :108 `"""Run database work on a dispatched thread and close its connections.`; body :130 `return await asyncio.to_thread(_run_and_close)`.
- `db_threads.py:133` `async def run_non_db_work(work: Callable[..., T], *args: Any, **kwargs: Any) -> T:`
  docstring :134 `"""Run work declared to reach no database, and check that declaration.`
- Callers found: `app/astrodash/domain/services/model_service.py:6,129,246,251,257,272,278,287,297,321` (`run_db_work` on model repository calls); `app/astrodash/domain/services/template_analysis_service.py:4,34` (`run_non_db_work`).
- Callers from `ui_views.py` or `views.py` classify, batch, or twins paths: not found. `views.py:268` uses `async_to_sync(spectrum_service.save_spectrum)` directly.
