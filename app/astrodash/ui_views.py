from django.conf import settings as django_settings
from django.shortcuts import render
from django.contrib import messages
from django.http import (
    HttpRequest,
    HttpResponse,
    HttpResponseRedirect,
    FileResponse,
    Http404,
    JsonResponse,
)
from django.middleware.csrf import get_token
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_POST
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.urls import reverse
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Optional

from astrodash.forms import (
    ClassifyForm,
    BatchForm,
    ModelSelectionForm,
    REDSHIFT_REQUIRED_MESSAGE,
    candidate_records_for_name,
    redshift_input_policy,
    takes_redshift_input,
)
from astrodash.infrastructure.ml.model_registry import (
    REDSHIFT_INPUT_REQUIRED,
    SURFACE_DASH_TWINS,
    get_definition,
    listed_definitions,
)
from astrodash.infrastructure.ml.leaderboard.page import build_leaderboard_context
from astrodash.core.usage import consent as usage_consent_cookies
from astrodash.core.usage import events as usage_events
from astrodash.core.model_access import (
    EntryLinkRefused,
    GateNotConfigured,
    begin_scope,
    clear_selection,
    credential_matches,
    end_scope,
    live_scope_model_id,
    model_access_required,
    redeem_entry_link,
    render_refusal,
    revalidate_session_model,
    scoped_flow_refusal,
)
from astrodash.surfaces import declared_surfaces
from astrodash.infrastructure.explorer import daep_bundle
from astrodash.middleware import TWINS_BUNDLE_URL_PREFIX
from astrodash.twins_upload_limits import (
    REFUSAL_ATTRIBUTE,
    CappedMemoryUploadHandler,
    UploadGate,
    UploadLimits,
    UploadRefused,
    declared_length_refusal,
)
from astrodash.services import (
    get_config,
    get_spectrum_processing_service,
    get_classification_service,
    get_spectrum_service,
    get_model_service,
    get_batch_processing_service,
    get_line_list_service,
    get_template_analysis_service,
    get_twins_search_service,
)
from astrodash.core.exceptions import (
    AmbiguousDesignationException,
    AppException,
    IncompleteSourceExportException,
    NoEligibleSpectrumException,
)
from astrodash.infrastructure.storage.wiserep_spectrum_repository import (
    WiserepUnusableSpectrumError,
)
from astrodash.infrastructure.wiserep.client import WiserepUnreachableError
from astrodash.shared.utils.helpers import sanitize_for_json
from astrodash.config.settings import get_settings
from astrodash.config.logging import get_logger
from asgiref.sync import async_to_sync
from bokeh.embed import components
from bokeh.plotting import figure
from bokeh.models import ColumnDataSource, HoverTool, Span, Label
import json
import re
import hashlib
import secrets
from django.core.cache import caches
from django.core.files.uploadedfile import SimpleUploadedFile

logger = get_logger(__name__)

# The classify page's re-run copy of an upload -- the file and the processed
# arrays -- is held only in this cache, never in the session, which is a
# Postgres row the nightly dump includes. The session keeps a random key to
# each entry (and the file's name and type), under the ``classify_`` prefix so
# a model-scope teardown sweeps the keys with every other classify artifact.
UPLOAD_COPY_CACHE = "upload_copies"
UPLOADED_FILE_SESSION_KEY = "classify_uploaded_file"
PROCESSED_COPY_SESSION_KEY = "classify_processed_copy_key"
# Where the processed arrays were kept before they moved to the cache. Dropped
# on the next classification so a session written earlier stops carrying them.
LEGACY_PROCESSED_SESSION_KEY = "classify_processed"


def _hold_upload_copy(value: dict) -> Optional[str]:
    """Store part of an upload's re-run copy in the upload-copy cache.

    A cache that cannot take the write costs only the re-run: the page asks for
    the file again next time, and the classification in hand still returns.

    Args:
        value: The entry to store (the file's bytes, or the processed arrays).

    Returns:
        The random key the entry was stored under, or None when it was not.
    """
    key = secrets.token_urlsafe(32)
    try:
        caches[UPLOAD_COPY_CACHE].set(
            key, value, timeout=get_settings().upload_copy_ttl_seconds
        )
    except Exception as exc:
        logger.warning(
            "Classify: the re-run copy was not cached (%s)", type(exc).__name__
        )
        return None
    return key


def _read_upload_copy(key: Any) -> Optional[dict]:
    """Fetch an entry of an upload's re-run copy.

    Args:
        key: The key the session holds for the entry.

    Returns:
        The entry, or None when it has expired, was never stored, or the cache
        could not be read.
    """
    if not isinstance(key, str) or not key:
        return None
    try:
        value = caches[UPLOAD_COPY_CACHE].get(key)
    except Exception as exc:
        logger.warning(
            "Classify: the re-run copy could not be read (%s)", type(exc).__name__
        )
        return None
    return value if isinstance(value, dict) else None


def _drop_upload_copy(key: Any) -> None:
    """Delete an entry of an upload's re-run copy, if there is one.

    Args:
        key: The key the session held for the entry.
    """
    if not isinstance(key, str) or not key:
        return
    try:
        caches[UPLOAD_COPY_CACHE].delete(key)
    except Exception as exc:
        logger.warning(
            "Classify: the re-run copy could not be deleted (%s)", type(exc).__name__
        )


def _discard_uploaded_file(session) -> None:
    """Forget the uploaded file: its session entry and its cached bytes.

    Args:
        session: The request's session.
    """
    held = session.pop(UPLOADED_FILE_SESSION_KEY, None)
    if isinstance(held, dict):
        _drop_upload_copy(held.get("key"))


def _discard_processed_copy(session) -> None:
    """Forget the cached processed arrays and the session's key to them.

    Args:
        session: The request's session.
    """
    _drop_upload_copy(session.pop(PROCESSED_COPY_SESSION_KEY, None))


def _discard_upload_copies(session) -> None:
    """Forget the whole re-run copy, as when the classify flow is left.

    Args:
        session: The request's session.
    """
    _discard_uploaded_file(session)
    _discard_processed_copy(session)


# Directory containing logo, favicon, etc. (app/astrodash/static/images/)
APP_STATIC_IMAGES_DIR = Path(__file__).resolve().parent / "static" / "images"

# File containing team member information.
TEAM_MEMBERS_JSON = Path(__file__).resolve().parent / "data" / "team_members.json"

# Safe MIME types for known extensions in that directory
APP_STATIC_MIME = {
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


def serve_app_static_image(request, path):
    """
    Serve static image files from app/astrodash/static/images/.
    Used for logo and favicon so they work without collectstatic/nginx volume.
    """
    if ".." in path or "/" in path or "\\" in path:
        raise Http404("Invalid path")
    file_path = (APP_STATIC_IMAGES_DIR / path).resolve()
    try:
        if not file_path.is_file():
            raise Http404("Not found")
        # Ensure we don't escape the app static images dir
        if not str(file_path).startswith(str(APP_STATIC_IMAGES_DIR.resolve())):
            raise Http404("Invalid path")
    except (OSError, ValueError):
        raise Http404("Not found")
    content_type = APP_STATIC_MIME.get(file_path.suffix.lower(), "application/octet-stream")
    return FileResponse(file_path.open("rb"), content_type=content_type)


def landing_page(request):
    """
    Renders the Astrodash landing page.
    """
    return render(request, 'astrodash/index.html')


def _team_affiliations_from_json():
    """Build affiliation/member objects for the template from data/team_members.json."""
    raw = json.loads(TEAM_MEMBERS_JSON.read_text(encoding="utf-8"))
    rows = raw.get("affiliations") or []
    rows = sorted(rows, key=lambda a: (a.get("order", 0), a.get("name") or ""))
    out = []
    for aff in rows:
        name = aff.get("name") or ""
        aff_ns = SimpleNamespace(name=name)
        members_in = sorted(
            aff.get("members") or [],
            key=lambda m: (m.get("order", 0), m.get("name") or ""),
        )
        aff_ns.members = [
            SimpleNamespace(
                name=m.get("name") or "",
                description=(m.get("description") or "").strip(),
                image=(m.get("image") or "").strip(),
                affiliation=aff_ns,
            )
            for m in members_in
        ]
        out.append(aff_ns)
    return out


def team_members(request):
    """
    Renders the Team Members page: affiliations (labs/universities) with
    members (picture, name, description).

    If ``data/team_members.json`` exists, it is the source of truth (good for
    prod when admin is unavailable). Otherwise rows come from the database.
    """
    if TEAM_MEMBERS_JSON.is_file():
        affiliations = _team_affiliations_from_json()
    return render(
        request,
        "astrodash/team_members.html",
        {"affiliations": affiliations},
    )


def privacy(request: HttpRequest) -> HttpResponse:
    """Render the privacy notice, with the control to change the choice.

    Args:
        request: The incoming request.

    Returns:
        The rendered notice. A visitor who accepted is shown their visitor ID,
        which they quote when asking for their records to be erased.

    Raises:
        Http404: While usage recording is off, since there is then nothing
            for the notice to describe.
    """
    if not usage_events.recording_enabled():
        raise Http404("Not found")
    return render(
        request,
        "astrodash/privacy.html",
        {
            "usage_visitor_id": usage_consent_cookies.verified_visitor_id(request),
            "usage_retention_days": get_settings().usage_retention_days,
        },
    )


def leaderboard(request):
    """Render standings for listed models on the monthly WISeREP challenge.

    Rankings come from ``astrodash/data/leaderboard/<YYYY-MM>.json`` produced
    by ``leaderboard.evaluate``. Titles and colors come from
    the model registry. Until a score file exists the listed models still
    appear, with metrics pending.
    """
    return render(
        request,
        "astrodash/leaderboard.html",
        build_leaderboard_context(request.GET.get("month")),
    )


def _bundle_files_present(bundle_dir: Path) -> bool:
    """Return whether a twins bundle's descriptor and both data files exist.

    Args:
        bundle_dir: The bundle directory.

    Returns:
        True when nothing the page needs is missing.
    """
    return all(
        (bundle_dir / name).is_file()
        for name in (
            daep_bundle.DESCRIPTOR_FILENAME,
            daep_bundle.META_FILENAME,
            daep_bundle.SPECTRA_FILENAME,
        )
    )


def spectral_twins(request):
    """Render the public DAEP Spectral Twins explorer.

    The page browses Henna Abunemeh's DAEP latent spaces of WISeREP spectra.
    Each dataset in ``daep_bundle.TWINS_DATASETS`` is a precomputed bundle the
    browser fetches from its own prefix under ``TWINS_BUNDLE_URL_PREFIX``; the
    ``dataset`` query parameter picks one, defaulting to the rest frame. A
    dataset is offered when its files are all present, and the selected one's
    descriptor is checked here so a missing or unrecognized bundle renders a
    clear state instead of a broken explorer.

    Args:
        request: The incoming request.

    Returns:
        The rendered explorer page, or its not-installed or unsupported state.
    """
    config = get_config()
    datasets = {dataset.id: dataset for dataset in daep_bundle.TWINS_DATASETS}
    selected = datasets.get(
        request.GET.get("dataset"), daep_bundle.DEFAULT_TWINS_DATASET
    )
    context = {
        "bundle_state": "ok",
        "twins_config": None,
        "twins_datasets": [
            {
                "id": dataset.id,
                "label": dataset.label,
                "available": _bundle_files_present(dataset.directory(config)),
            }
            for dataset in daep_bundle.TWINS_DATASETS
        ],
        "twins_selected_dataset": selected.id,
    }
    bundle_dir = selected.directory(config)
    if not _bundle_files_present(bundle_dir):
        context["bundle_state"] = "missing"
        return render(request, "astrodash/explorer/spectral_twins.html", context)
    try:
        descriptor = daep_bundle.read_descriptor(
            bundle_dir / daep_bundle.DESCRIPTOR_FILENAME
        )
    except (daep_bundle.BundleError, ValueError) as exc:
        logger.error("DAEP twins bundle %s descriptor rejected: %s", selected.id, exc)
        context["bundle_state"] = "unsupported"
        return render(request, "astrodash/explorer/spectral_twins.html", context)

    prefix = TWINS_BUNDLE_URL_PREFIX + selected.url_suffix
    twins_config = {
        "metaUrl": prefix + daep_bundle.META_FILENAME,
        "spectraUrl": prefix + daep_bundle.SPECTRA_FILENAME,
        "bundleId": descriptor["bundle_id"],
        "N": descriptor["N"],
        "W": descriptor["W"],
        "metaBytes": descriptor["files"][daep_bundle.META_FILENAME],
        "datasetId": selected.id,
        "selectionReportUrl": reverse("astrodash:twins_selection"),
        "csrfToken": get_token(request),
    }
    literature = (
        Path(config.daep_twins_literature_dir) / daep_bundle.LITERATURE_FILENAME
    )
    if literature.is_file():
        twins_config["literatureUrl"] = (
            TWINS_BUNDLE_URL_PREFIX
            + daep_bundle.LITERATURE_URL_SUFFIX
            + daep_bundle.LITERATURE_FILENAME
        )
    context["twins_config"] = twins_config
    return render(request, "astrodash/explorer/spectral_twins.html", context)


MAX_SELECTION_NAME_LENGTH = ClassifyForm.base_fields["supernova_name"].max_length


@require_POST
def twins_selection(request: HttpRequest) -> HttpResponse:
    """Record an object a visitor selected in the public twins explorer.

    The explorer page posts here from the handlers of the visitor's own
    actions only, so the page's default object, a redraw and a prefetch are not
    counted. The name is checked for shape only: the bundle's metadata is too
    large to consult per report.

    Args:
        request: A POST carrying ``dataset`` and ``object``.

    Returns:
        204 when recorded, or 400 when the dataset is unknown or the name is
        empty, too long or carries a control character.
    """
    dataset = request.POST.get("dataset", "")
    name = request.POST.get("object", "").strip()
    known = {item.id for item in daep_bundle.TWINS_DATASETS}
    if (
        dataset not in known
        or not name
        or len(name) > MAX_SELECTION_NAME_LENGTH
        or not name.isprintable()
    ):
        return HttpResponse(status=400)
    usage_events.record_twins_selection(request, dataset, name)
    return HttpResponse(status=204)


@require_POST
def usage_consent(request: HttpRequest) -> HttpResponse:
    """Record a visitor's choice about being identified in usage events.

    The banner and the privacy page post here. A plain form post is
    redirected back to the page it came from; a post made by page script gets
    a 204 so the page, which may hold a classification result that exists
    only in that response, stays as it is.

    Args:
        request: A POST carrying ``action`` (accept, decline or withdraw) and
            an optional ``next`` path on this site.

    Returns:
        A redirect or a 204 carrying the consent cookies, 400 for an unknown
        action, or 429 to page script when an accept could not issue a
        visitor ID because the hourly cap is reached.
    """
    action = request.POST.get("action", "")
    if action not in usage_consent_cookies.ACTIONS:
        return HttpResponse(status=400)
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        response = HttpResponse(status=204)
    else:
        target = request.POST.get("next", "")
        if not (
            target.startswith("/")
            and url_has_allowed_host_and_scheme(
                target,
                allowed_hosts={request.get_host()},
                require_https=request.is_secure(),
            )
        ):
            target = reverse("astrodash:landing_page")
        response = HttpResponseRedirect(target)
    if not usage_consent_cookies.apply_choice(request, action, response):
        if response.status_code == 204:
            # The choice was not recorded, so the banner script must keep the
            # banner up rather than remove it.
            return HttpResponse(status=429)
    return response


@xframe_options_sameorigin
@model_access_required("dash_twins")
def dash_twins(request):
    """
    Renders the DASH Twins Explorer (embedding visualization).
    UI is in astrodash/explorer/dash_twins.html; data is loaded via dash_twins_data.

    Authorized from the *selected* model per KTD5: the page shows a
    model-agnostic global payload and reads no classification artifact, so it
    stays browsable before any classification has run, exactly as today.
    """
    return render(request, "astrodash/explorer/dash_twins.html")


@model_access_required("dash_twins_data", as_json=True)
def dash_twins_data(request):
    """
    Serves the DASH Twins payload JSON from {data_dir}/explorer (same as models, templates).
    Generate with extract_payload.py --build-artifacts (optionally --out-dir to data_dir/explorer).

    Authorized from the *selected* model, for the same reason as the page it
    feeds: the payload is global and carries nothing from a classification.
    """
    path = Path(get_config().data_dir) / "explorer" / "dash_twins_payload.json"
    if not path.is_file():
        raise Http404("DASH Twins data not found. Run extract_payload.py --build-artifacts "
                      "and ensure files are in ASTRODASH_DATA_DIR/explorer/.")
    return FileResponse(
        open(path, "rb"),
        content_type="application/json",
        as_attachment=False,
    )


@model_access_required("twins_search", from_classified=True, as_json=True)
def twins_search(request):
    """
    POST or GET: run twins search using the DASH embedding stored in session
    (set after classifying a spectrum with DASH). Returns JSON with query_umap,
    query_pca, twin_indices, twin_similarities, and optionally user_spectrum.

    Authorized from the *classified* model per KTD5: this is the one twins
    route that consumes a classification artifact (the stashed embedding), so
    the model that produced that artifact decides whether it may be searched.
    """
    import numpy as np
    embedding = request.session.get('classify_dash_embedding')
    if not embedding or not isinstance(embedding, list) or len(embedding) != 1024:
        return JsonResponse(
            {'error': 'No DASH embedding in session. Classify a spectrum with DASH first.'},
            status=400,
        )
    try:
        k = 20
        if request.method == 'POST' and request.POST.get('k'):
            k = int(request.POST.get('k'))
        elif request.method == 'GET' and request.GET.get('k'):
            k = int(request.GET.get('k'))
        k = max(1, min(50, k))
        svc = get_twins_search_service()
        result = svc.find_twins(np.array(embedding, dtype=np.float32), k=k)
        data = dict(result)
        stored = _read_upload_copy(request.session.get(PROCESSED_COPY_SESSION_KEY))
        if stored:
            data['user_spectrum'] = {
                'wave': stored.get('x', []),
                'flux': stored.get('y', []),
            }
        response = JsonResponse(data)
        usage_events.record_twins_search(
            request, request.session.get('classify_twins_designation')
        )
        return response
    except Exception as e:
        logger.exception("twins_search failed")
        return JsonResponse({'error': str(e)}, status=500)


# Shown when a valid, unexpired link is presented with the wrong credential.
# Generic by design: it confirms nothing about the link, the model, or how close
# the attempt was.
GATE_CREDENTIAL_ERROR = "That access code was not accepted. Please try again."


def model_gate(request, token):
    """Redeem a model-scoped entry link and prompt for the shared credential.

    The only way into a gated model. A GET renders the prompt; a POST checks the
    submitted credential and, when it matches, establishes a session scoped to
    the link's model. The link's deadline is re-checked on both, so a link that
    lapses between the prompt and the submit is refused rather than honored.

    Every refusal -- expired, tampered, malformed -- renders the same page with
    the same wording, so the response discloses nothing about which models
    exist. A link whose model has since been published redirects into the normal
    public flow instead of refusing, so a reviewer is never locked out of a
    model that is now public.

    Args:
        request: The current request.
        token: The signed entry-link token from the path.

    Returns:
        HttpResponse: The credential prompt, a redirect into the classification
        flow, or the refusal page.
    """
    try:
        link = redeem_entry_link(token)
    except EntryLinkRefused:
        return render_refusal(request)
    except GateNotConfigured:
        # The route exists in every deployment, gated model or not, so a visitor
        # can reach it while the gate is unconfigured -- which is the shipped
        # default, since the roster carries no gated model and the startup check
        # therefore never runs. Fail closed onto the refusal page rather than a
        # framework error page: this may be the first thing a reviewer sees.
        logger.error("Model gate: link presented while the gate is unconfigured")
        return render_refusal(request)

    definition = get_definition(link.model_id)
    if definition is None or not definition.requires_credential:
        # The model has been published (or left the registry) since the link was
        # minted: there is nothing to gate, so the link becomes an ordinary way
        # in rather than a refusal.
        _discard_upload_copies(request.session)
        end_scope(request.session)
        if definition is None:
            return HttpResponseRedirect(
                reverse("astrodash:model_selection") + "?action=classify"
            )
        request.session["selected_model_type"] = link.model_id
        return HttpResponseRedirect(reverse("astrodash:classify"))

    context = {}
    if request.method == "POST":
        try:
            accepted = credential_matches(request.POST.get("credential"))
        except GateNotConfigured:
            logger.error("Model gate: credential submitted while the gate is unconfigured")
            return render_refusal(request)
        if accepted:
            _discard_upload_copies(request.session)
            begin_scope(request.session, link)
            logger.info("Model gate: scope established for model_type=%s", link.model_id)
            return HttpResponseRedirect(reverse("astrodash:classify"))
        # A wrong credential on a still-valid link is retryable: redisplay the
        # prompt with a generic error rather than burning the link.
        logger.warning("Model gate: credential rejected")
        context["credential_error"] = GATE_CREDENTIAL_ERROR

    return render(request, "astrodash/model_gate.html", context)


@require_POST
def end_model_scope(request):
    """End a model-scoped session explicitly, discarding everything it produced.

    A POST, because it changes server state; idempotent, so an unscoped visitor
    (or a second click) simply lands back on the public picker. Navigating away
    is deliberately not treated as an implicit end -- only this is.

    Args:
        request: The current request.

    Returns:
        HttpResponse: A redirect to the public model-selection page.
    """
    was_scoped = live_scope_model_id(request.session) is not None
    _discard_upload_copies(request.session)
    end_scope(request.session)
    if was_scoped:
        messages.success(request, "Session ended. Choose a model to continue.")
    return HttpResponseRedirect(
        reverse('astrodash:model_selection') + '?action=classify'
    )


def model_selection(request):
    """
    Handles model selection page - allows choosing between dash/transformer or uploading a custom model.
    """
    # A scoped session picks nothing: it is locked to one model, and its way out
    # is the explicit end action, not this page. Refused before the POST handler
    # so a hand-crafted selection cannot move a scope onto another model.
    refusal = scoped_flow_refusal(request)
    if refusal is not None:
        return refusal

    action_type = request.GET.get('action', 'classify')  # 'classify' or 'batch'
    # Listed model definitions drive the selection cards (title, description,
    # color, feature tags, icon, recommended badge, and order). An unlisted
    # model renders no card here, for the classify action and the batch action
    # alike; the selection form's choices are drawn from the same listing, so
    # a POST naming an unlisted model is refused rather than silently accepted.
    model_definitions = listed_definitions()
    form = ModelSelectionForm(request.POST or None, request.FILES or None)

    # Populate existing user model options (must be done before is_valid() on POST too)
    try:
        model_service = get_model_service()
        existing_models = async_to_sync(model_service.list_models)()
    except Exception:
        logger.exception("Failed to list existing user models")
        existing_models = []

    existing_model_choices = [("", "— Select a model —")]
    for m in existing_models:
        display_name = (m.name or "").strip() or m.id
        owner = (m.owner or "").strip()
        label = f"{display_name} ({owner})" if owner else display_name
        existing_model_choices.append((m.id, label))

    form.fields["existing_model_id"].choices = existing_model_choices

    show_upload_section = False
    if request.method == 'POST':
        logger.info(
            "Model selection POST: FILES keys=%s, POST model_type=%s",
            list(request.FILES.keys()) if request.FILES else [],
            request.POST.get("model_type"),
        )
        form = ModelSelectionForm(request.POST, request.FILES)
        form.fields["existing_model_id"].choices = existing_model_choices
        if form.is_valid():
            model_type = form.cleaned_data.get('model_type')
            action_type = form.cleaned_data.get('action_type') or action_type
            logger.info("Model selection form valid: model_type=%s, action_type=%s", model_type, action_type)

            # Handle model upload
            if model_type == 'upload':
                model_file = request.FILES.get('model_file')
                if not model_file:
                    logger.warning("Model upload attempted but no 'model_file' in request.FILES")
                    messages.error(request, "No file was received. Ensure the form uses enctype='multipart/form-data' "
                                   "and you selected a file.")
                    return render(
                        request,
                        'astrodash/model_selection.html',
                        {
                            'form': form,
                            'model_definitions': model_definitions,
                            'action_type': action_type,
                            'existing_models_count': len(existing_models),
                            'show_upload_section': True,
                        },
                    )
                class_mapping = form.cleaned_data.get('class_mapping')
                input_shape = form.cleaned_data.get('input_shape')
                model_name = form.cleaned_data.get('model_name')
                model_description = form.cleaned_data.get('model_description')

                try:
                    model_service = get_model_service()
                    model_content = model_file.read()
                    logger.info(
                        "Model upload: filename=%s, size=%s bytes, saving to storage then DB",
                        model_file.name,
                        len(model_content),
                    )
                    user_model, model_info = async_to_sync(model_service.upload_model)(
                        model_content=model_content,
                        filename=model_file.name,
                        class_mapping_str=class_mapping,
                        input_shape_str=input_shape,
                        name=model_name,
                        description=model_description,
                        owner=request.user.username if request.user.is_authenticated else None,
                    )
                    logger.info("Model upload succeeded: model_id=%s, name=%s", user_model.id, user_model.name)

                    messages.success(request, f"Model '{model_name}' saved successfully.")
                    if model_info.get("validation_passed") is False:
                        messages.warning(
                            request,
                            "Forward-pass validation failed (dummy run had a shape mismatch). You can still use this "
                            "model for classification—real inputs may work."
                        )

                    # After upload, refresh the list of existing models and stay on this page
                    try:
                        existing_models = async_to_sync(model_service.list_models)()
                    except Exception:
                        logger.exception("Failed to refresh existing user models after upload")
                        existing_models = []

                    # Ensure the model we just saved appears in the list (avoids transaction/visibility quirks)
                    existing_ids = [str(m.id) for m in existing_models]
                    if str(user_model.id) not in existing_ids:
                        logger.info("Newly uploaded model %s not in list_models() yet; prepending", user_model.id)
                        existing_models = [user_model] + list(existing_models)

                    logger.info("Model selection after upload: %d models in list", len(existing_models))

                    existing_model_choices = [("", "— Select a model —")]
                    for m in existing_models:
                        display_name = (m.name or "").strip() or m.id
                        owner = (m.owner or "").strip()
                        label = f"{display_name} ({owner})" if owner else display_name
                        existing_model_choices.append((str(m.id), label))

                    form = ModelSelectionForm()
                    form.fields["existing_model_id"].choices = existing_model_choices
                    form.fields["action_type"].initial = action_type

                    return render(
                        request,
                        'astrodash/model_selection.html',
                        {
                            'form': form,
                            'model_definitions': model_definitions,
                            'action_type': action_type,
                            'existing_models_count': len(existing_models),
                            'show_upload_section': False,
                        },
                    )

                except AppException as e:
                    logger.warning("Model upload AppException: %s", e.message)
                    messages.error(request, f"Model upload error: {e.message}")
                    return render(
                        request,
                        'astrodash/model_selection.html',
                        {
                            'form': form,
                            'model_definitions': model_definitions,
                            'action_type': action_type,
                            'existing_models_count': len(existing_models),
                            'show_upload_section': True,
                        },
                    )
                except Exception as e:
                    logger.exception("Model upload failed")
                    messages.error(request, f"An unexpected error occurred during model upload: {str(e)}")
                    return render(
                        request,
                        'astrodash/model_selection.html',
                        {
                            'form': form,
                            'model_definitions': model_definitions,
                            'action_type': action_type,
                            'existing_models_count': len(existing_models),
                            'show_upload_section': True,
                        },
                    )
            elif model_type == "user_model":
                # Use an existing uploaded model
                selected_id = (form.cleaned_data.get("existing_model_id") or "").strip()
                if not selected_id:
                    messages.error(request, "Please select an uploaded model from the list.")
                    return render(
                        request,
                        'astrodash/model_selection.html',
                        {
                            'form': form,
                            'model_definitions': model_definitions,
                            'action_type': action_type,
                            'existing_models_count': len(existing_models),
                            'show_upload_section': True,
                        },
                    )
                request.session['selected_model_id'] = selected_id
                request.session['selected_model_type'] = 'user_uploaded'
                logger.info("Session set: selected_model_type=user_uploaded, selected_model_id=%s", selected_id)
            else:
                # Store selected model type in session
                request.session['selected_model_type'] = model_type
                request.session.pop('selected_model_id', None)  # Clear any previous user model

            # Redirect to the appropriate page
            if action_type == 'batch':
                return HttpResponseRedirect(reverse('astrodash:batch_process_ui'))
            else:
                return HttpResponseRedirect(reverse('astrodash:classify'))
        else:
            # Form invalid: log errors and show upload section if they were trying to upload
            logger.warning("Model selection form invalid: errors=%s", form.errors.as_json() if form.errors else None)
            upload_fields = {'model_file', 'model_name', 'class_mapping', 'input_shape', 'existing_model_id'}
            has_upload_error = any(f in form.errors for f in upload_fields)
            show_upload_section = (request.POST.get('model_type') == 'upload') or has_upload_error

    # Pre-populate action_type in form
    form.fields['action_type'].initial = action_type
    context = {
        'form': form,
        'model_definitions': model_definitions,
        'action_type': action_type,
        'existing_models_count': len(existing_models),
        'show_upload_section': show_upload_section,
    }
    return render(request, 'astrodash/model_selection.html', context)


def _preserved_classify_fields(
    model_value: str, supernova_name: str, params: dict
) -> list:
    """Hidden fields that carry a by-name resubmission's other settings.

    The epoch control and the ambiguity choices each submit their own form, so
    the settings the researcher already chose travel with them rather than
    reverting to the form defaults.

    Args:
        model_value: The value the form's model field must carry to validate.
        supernova_name: The designation the resubmission is for.
        params: The parameters the last classification ran with.

    Returns:
        A list of ``(field name, value)`` pairs to render as hidden inputs.
        ``known_z`` appears only when it is set and ``redshift`` only when one
        is held, so an unknown redshift is resubmitted as unknown rather than
        as zero (R11).
    """
    fields = [
        ("model", model_value),
        ("supernova_name", supernova_name),
        ("smoothing", params.get("smoothing")),
        ("min_wave", params.get("minWave")),
        ("max_wave", params.get("maxWave")),
    ]
    if params.get("knownZ"):
        fields.append(("known_z", "on"))
    if params.get("zValue") is not None:
        fields.append(("redshift", params.get("zValue")))
    return fields


def _submitted_classify_fields(form: ClassifyForm) -> Dict[str, Any]:
    """Return the classify form's values as submitted, keyed by event field.

    The model is left out: it comes from the session, and the event records
    the model that actually ran.

    Args:
        form: The bound, valid classify form.

    Returns:
        The submitted parameters under their usage-event field names.
    """
    data = form.cleaned_data
    return {
        "object_name": data.get("supernova_name"),
        "smoothing": data.get("smoothing"),
        "min_wave": data.get("min_wave"),
        "max_wave": data.get("max_wave"),
        "known_z": data.get("known_z"),
        "redshift": data.get("redshift"),
        "source_spectrum_id": data.get("source_spectrum_id"),
    }


def _format_retrieved_at(retrieved_at) -> str:
    """Render a retrieval time for the result line and the session.

    Args:
        retrieved_at: The time the spectrum was retrieved, or ``None``.

    Returns:
        The time as text, empty when none was recorded or when the value is
        not a time at all. Text rather than a datetime because the result line
        is held in the session between the classification and an overlay
        re-render, and the session is JSON-encoded -- so, as with the source
        identifiers, only a value that really is a string leaves here.
    """
    if isinstance(retrieved_at, str):
        return retrieved_at.strip()
    if retrieved_at is None:
        return ""
    try:
        formatted = retrieved_at.strftime("%Y-%m-%d %H:%M:%S %Z")
    except AttributeError:
        return ""
    return formatted.strip() if isinstance(formatted, str) else ""


def _source_redshift(spectrum):
    """Return a spectrum's redshift, but only when it is a real number.

    The value reaches ``params["zValue"]``, which is both handed to processing
    and signed into the session, so a non-numeric value fails the response
    rather than this call. ``is not None`` is not enough of a check: anything
    stand-in-shaped passes it. ``bool`` is excluded deliberately -- it is an
    ``int`` subclass, and a numpy bool reaching a session write is a break this
    project has already had.

    Args:
        spectrum: The spectrum the lookup produced.

    Returns:
        The redshift as a number, or None when the source records none.
    """
    redshift = getattr(spectrum, "redshift", None)
    if isinstance(redshift, bool) or not isinstance(redshift, (int, float)):
        return None
    return redshift


def _attributed_source_redshift(session):
    """Return the redshift the last by-name classification took from the source.

    The redshift field comes back filled in with whatever the previous lookup
    put there, so a field still holding that value has not been edited -- it
    belongs to the object or the epoch that was classified before, not to the
    researcher. Both halves are read back out of what that classification
    already wrote: the provenance entry says the value was the source's, and
    ``classify_last_params`` holds the value itself. Nothing new is written to
    the session here, and the same type check as ``_source_redshift`` applies on
    the way back out, because a session is only as trustworthy as what encoded
    into it.

    Args:
        session: The request's session.

    Returns:
        The redshift the previous classification attributed to the source, or
        None when the previous classification was not by name, took its
        redshift from the researcher, or recorded no usable number.
    """
    held = session.get("classify_spectrum_provenance")
    if not isinstance(held, dict) or not held.get("redshift_from_source"):
        return None
    last_params = session.get("classify_last_params")
    if not isinstance(last_params, dict):
        return None
    redshift = last_params.get("redshift")
    if isinstance(redshift, bool) or not isinstance(redshift, (int, float)):
        return None
    return redshift


def _offered_source_redshift(session):
    """Return the redshift the source held at the last by-name classification.

    Distinct from ``_attributed_source_redshift``, which reports what was
    *used*: this reports what was *available*. It is the evidence that the page
    the current submission came from had already shown the researcher a source
    redshift -- so a redshift box that comes back empty, or a Known Redshift box
    that comes back unchecked, is an opt-out rather than a first lookup that has
    not been offered anything yet. It survives the opt-out itself, which is what
    makes the opt-out stick instead of springing back on the next submit.

    The same type check as ``_source_redshift`` applies on the way back out: the
    value round-trips through a JSON-encoded session, and a session is only as
    trustworthy as what encoded into it.

    Args:
        session: The request's session.

    Returns:
        The redshift the source recorded for the last by-name classification,
        or None when the previous classification was not by name or the source
        recorded no usable number.
    """
    held = session.get("classify_spectrum_provenance")
    if not isinstance(held, dict):
        return None
    redshift = held.get("source_redshift")
    if isinstance(redshift, bool) or not isinstance(redshift, (int, float)):
        return None
    return redshift


def _source_spectrum_id(spectrum) -> str:
    """Return a spectrum's source identifier, but only when it is a real string.

    Both the result line and ``classify_last_params`` are signed into the
    session after the view has already succeeded, so a value that cannot be
    JSON-encoded fails the response rather than the call that produced it --
    the same shape of break a numpy bool caused once before. Truthiness is not
    enough of a check: anything stand-in-shaped is truthy and survives an
    ``or ""`` fallback. A spectrum whose identifier is not a string did not come
    from a by-name lookup and has nothing to carry.

    Args:
        spectrum: The spectrum the lookup or upload produced.

    Returns:
        The source spectrum identifier, or an empty string when there is none.
    """
    spectrum_id = getattr(spectrum, "source_spectrum_id", None)
    return spectrum_id if isinstance(spectrum_id, str) else ""


def _wiserep_object_url(spectrum, record: dict) -> str:
    """Return the WISeREP page for the object a spectrum was fetched for.

    The candidate record is read first: a spectrum retained before the
    identifier was kept is served with the ``meta`` it was saved with, while
    the candidate set resolved since carries the identifier for the same
    epoch. The identifier is upstream data placed into a link, so it is used
    only when it is a plain decimal number; anything else, or no identifier at
    all, links to WISeREP itself.

    Args:
        spectrum: The spectrum a by-name lookup served.
        record: The stored candidate record for that spectrum, or an empty
            mapping when none matched.

    Returns:
        The object's page under the configured WISeREP origin, or that
        origin's front page when the object is not known.
    """
    base = get_settings().wiserep_base_url.rstrip("/")
    meta = getattr(spectrum, "meta", None)
    for object_id in (
        record.get("object_id"),
        meta.get("object_id") if isinstance(meta, dict) else None,
    ):
        if isinstance(object_id, str) and re.fullmatch(r"[0-9]+", object_id):
            return f"{base}/object/{object_id}"
    return f"{base}/"


def _spectrum_provenance(spectrum, records: list, requested_id) -> dict:
    """Describe the spectrum a by-name lookup served.

    Args:
        spectrum: The spectrum the lookup returned.
        records: The candidate records resolved for the designation, which
            carry the observation date, instrument and quality the result line
            reads (R7).
        requested_id: The epoch identifier the researcher chose, or ``None``
            when the automatic selection stood.

    Returns:
        A mapping for the result line, or an empty mapping when the spectrum
        carries no source identity -- an upload, for instance.
    """
    spectrum_id = _source_spectrum_id(spectrum)
    if not spectrum_id:
        return {}
    designation = getattr(spectrum, "object_designation", "")
    if not isinstance(designation, str):
        designation = ""
    record = next(
        (
            item
            for item in records
            if str(item.get("source_spectrum_id")) == str(spectrum_id)
        ),
        {},
    )
    chosen = bool(requested_id) and str(requested_id) == str(spectrum_id)
    return {
        "designation": designation,
        "source_spectrum_id": spectrum_id,
        "observation_date": (record.get("observation_date") or "").strip(),
        "instrument": (record.get("instrument") or "").strip(),
        "quality": (record.get("quality") or "").strip(),
        "retrieved_at": _format_retrieved_at(getattr(spectrum, "retrieved_at", None)),
        "selection_basis": (
            "the epoch you chose" if chosen else "the earliest eligible observation"
        ),
        "wiserep_url": _wiserep_object_url(spectrum, record),
    }


def _by_name_refusal(error: AppException) -> dict:
    """Classify a by-name failure for the lookup report.

    Each condition the lookup refuses on reports distinctly (R17): the kind
    decides what the page offers alongside the message -- the matching objects
    for an ambiguous designation, the other epochs for an unusable spectrum.

    Args:
        error: The failure the lookup raised.

    Returns:
        A mapping of ``kind`` and ``message``.
    """
    if isinstance(error, AmbiguousDesignationException):
        kind = "ambiguous"
    elif isinstance(error, WiserepUnusableSpectrumError):
        kind = "unusable"
    elif isinstance(error, NoEligibleSpectrumException):
        kind = "no_eligible"
    elif isinstance(error, IncompleteSourceExportException):
        kind = "incomplete"
    elif isinstance(error, WiserepUnreachableError):
        kind = "unreachable"
    else:
        kind = "other"
    return {"kind": kind, "message": error.message}


def _build_classify_form(
    effective_model, data=None, files=None, initial=None, object_name=None
):
    """Build the classification form bound to the model that will actually run.

    The effective model drives both the form's choices and its redshift policy
    (KTD10). Without it the two disagree in a scoped session: a gated model is
    unlisted, so its id is in no listed choice set, and the submission would
    fail validation before the view ever consulted the scope.

    Args:
        effective_model: The model that will run -- the scoped model when a
            scope is live, otherwise the session's selection.
        data: Bound POST data, or ``None`` for an unbound form.
        files: Bound files, or ``None``.
        initial: Initial field values, or ``None``.
        object_name: The designation whose eligible spectra the epoch control
            offers, or ``None`` when none is in play.

    Returns:
        ClassifyForm: The form, with the user-uploaded entry hidden from the
        dropdown unless it is what was selected (it travels as a hidden input).
    """
    form = ClassifyForm(
        data,
        files,
        initial=initial,
        effective_model=effective_model,
        object_name=object_name,
    )
    if effective_model != 'user_uploaded':
        form.fields['model'].choices = [
            c for c in form.fields['model'].choices if c[0] != 'user_uploaded'
        ]
    return form


@model_access_required()
def classify(request):
    """
    Handles spectrum classification via the UI.
    """
    # A scope whose model has been published dissolves here, and a public
    # session whose model stopped being selectable is returned to the picker
    # (R35), before any of it reaches a classification.
    stale = revalidate_session_model(request, action='classify')
    if stale is not None:
        return stale

    # The model that will actually run: the scope first, then the session's
    # selection (KTD10). Inside a scope the selection cannot influence which
    # model executes, so a stale user-model id is dropped with it.
    scoped_model_type = live_scope_model_id(request.session)
    selected_model_type = request.session.get('selected_model_type')
    selected_model_id = request.session.get('selected_model_id') or None
    if selected_model_id == '':
        selected_model_id = None
    if scoped_model_type is not None:
        selected_model_type = scoped_model_type
        selected_model_id = None

    # If no model selected, redirect to model selection
    if selected_model_type is None:
        return HttpResponseRedirect(reverse('astrodash:model_selection') + '?action=classify')

    # User chose "Use uploaded model" but no id in session → redirect to re-pick
    if selected_model_type == 'user_uploaded' and not selected_model_id:
        clear_selection(request.session)
        messages.warning(request, "Please select an uploaded model again.")
        return HttpResponseRedirect(reverse('astrodash:model_selection') + '?action=classify')

    form_files = request.FILES or None
    injected_cached_file = False
    injected_source_key = None
    posted_supernova_name = ""
    if request.method == 'POST':
        posted_supernova_name = (request.POST.get('supernova_name') or '').strip()
        posted_file = request.FILES.get('file')
        cached_file = request.session.get(UPLOADED_FILE_SESSION_KEY)
        # Browsers clear file inputs after submit; if the user submits again with no new
        # source selected, reuse the previously uploaded file from the re-run copy.
        if not posted_file and not posted_supernova_name and isinstance(cached_file, dict):
            copy = _read_upload_copy(cached_file.get("key"))
            raw_content = copy.get("content") if copy else None
            if isinstance(raw_content, bytes):
                restored_file = SimpleUploadedFile(
                    name=cached_file.get('name') or 'uploaded_spectrum.dat',
                    content=raw_content,
                    content_type=cached_file.get('content_type') or 'application/octet-stream',
                )
                form_files = request.FILES.copy()
                form_files['file'] = restored_file
                injected_cached_file = True
                injected_source_key = copy.get("source_key")
            else:
                # The copy has expired or was lost (a pod restart empties the
                # cache), so the page asks for the file again.
                _discard_uploaded_file(request.session)

    form = _build_classify_form(
        selected_model_type,
        request.POST or None,
        form_files,
        object_name=posted_supernova_name or None,
    )
    # Display label for "Model Used" when a user model is selected
    selected_model_display = None
    if selected_model_type == 'user_uploaded' and selected_model_id:
        try:
            model_service = get_model_service()
            um = async_to_sync(model_service.get_model)(selected_model_id)
            selected_model_display = (um.name or "").strip() or selected_model_id
        except Exception:
            selected_model_display = "User uploaded model"
    # In a scoped session the model control is not a choice: it renders
    # disabled, naming the one model the scope allows.
    scoped_model_display = None
    if scoped_model_type is not None:
        scoped_definition = get_definition(scoped_model_type)
        scoped_model_display = (
            scoped_definition.title if scoped_definition else scoped_model_type
        )
    # The value a by-name resubmission must put in the model field for the
    # form to validate. The view takes the model it runs from the scope or the
    # session regardless, so this only has to be a choice the form accepts.
    classify_model_field_value = scoped_model_type or selected_model_type

    # Result surfaces (the tab strip and its panes) come from the *selected*
    # model's declared list per KTD5, so a fresh page load already shows every
    # tab the chosen model offers, before any classification has run.
    result_surfaces = declared_surfaces(selected_model_type)
    context = {
        'form': form,
        'selected_model_type': selected_model_type,
        'selected_model_id': selected_model_id,
        'selected_model_display': selected_model_display,
        'scoped_model_type': scoped_model_type,
        'scoped_model_display': scoped_model_display,
        'result_surfaces': result_surfaces,
        'result_surface_ids': tuple(surface.id for surface in result_surfaces),
        # Whether the model that will actually run takes a redshift as an input;
        # a model that declines it renders neither redshift control.
        'show_redshift_controls': takes_redshift_input(selected_model_type),
        'persisted_file_name': (request.session.get(UPLOADED_FILE_SESSION_KEY) or {}).get('name'),
        # The by-name lookup report: the selected spectrum, the epoch control
        # and any refusal. Empty until a by-name lookup has run.
        "spectrum_provenance": {},
        "redshift_from_source": False,
        "lookup_refusal": None,
        "ambiguous_choices": [],
        "show_epoch_control": False,
        "preserved_fields": [],
        "by_name_submitted": False,
    }

    # Fresh page entry should not keep a previously persisted file/params.
    if request.method == 'GET':
        has_overlay_qs = (
            request.GET.get('overlay_apply') == '1'
            or bool(request.GET.getlist('overlay_elements'))
            or bool(request.GET.getlist('overlay_templates'))
        )
        if not has_overlay_qs:
            _discard_uploaded_file(request.session)
            request.session.pop('classify_last_params', None)
            request.session.pop('classify_input_source_key', None)
            request.session.pop("classify_spectrum_provenance", None)
            context['persisted_file_name'] = None

    # GET with overlay params: re-render plot from session with new overlays (no re-classification)
    if request.method == "GET" and request.session.get(PROCESSED_COPY_SESSION_KEY):
        overlay_elements_get = request.GET.getlist('overlay_elements')
        overlay_templates_get = request.GET.getlist('overlay_templates')
        overlay_apply_get = request.GET.get('overlay_apply') == '1'
        if overlay_apply_get or overlay_elements_get or overlay_templates_get:
            stored = _read_upload_copy(request.session.get(PROCESSED_COPY_SESSION_KEY))
            try:
                processed = SimpleNamespace(x=stored['x'], y=stored['y'])
            except (KeyError, TypeError):
                processed = None
            if processed:
                plot_wave_min = request.session.get('classify_plot_wave_min')
                plot_wave_max = request.session.get('classify_plot_wave_max')
                show_templates_section = request.session.get('classify_show_templates_section', False)
                formatted_results = request.session.get('classify_results', {'best_matches': []})
                _annotate_best_match_template_variant_counts(formatted_results, show_templates_section)
                request.session['classify_results'] = formatted_results
                request.session.modified = True
                display_model_type = request.session.get('classify_model_type', '')
                element_lines_data = []
                template_spectra_data = []
                if overlay_elements_get and plot_wave_min is not None and plot_wave_max is not None:
                    line_svc = get_line_list_service()
                    filtered = line_svc.filter_wavelengths_by_range(plot_wave_min, plot_wave_max)
                    for el in overlay_elements_get:
                        if el and el in filtered:
                            element_lines_data.append((el, filtered[el]))
                if overlay_templates_get and show_templates_section:
                    template_svc = get_template_analysis_service()
                    for spec in overlay_templates_get:
                        _append_template_overlay_from_spec(template_svc, spec, template_spectra_data)
                plot_script, plot_div = _create_bokeh_plot(
                    processed,
                    element_lines=element_lines_data if element_lines_data else None,
                    template_spectra=template_spectra_data if template_spectra_data else None,
                    wave_min=plot_wave_min,
                    wave_max=plot_wave_max,
                )
                # API base for plot customization (relative path so fetch is same-origin)
                plot_api_base = reverse('astrodash_api:line_list_elements').rsplit('/', 1)[0]
                try:
                    available_elements = get_line_list_service().get_available_elements()
                except Exception:
                    available_elements = []
                context.update({
                    'results': formatted_results,
                    'plot_script': plot_script,
                    'plot_div': plot_div,
                    'model_type': display_model_type,
                    'success': True,
                    'has_dash_embedding': bool(request.session.get('classify_dash_embedding')),
                    'plot_wave_min': plot_wave_min,
                    'plot_wave_max': plot_wave_max,
                    'show_templates_section': show_templates_section,
                    'plot_api_base': plot_api_base,
                    'overlay_elements': overlay_elements_get,
                    'overlay_templates': overlay_templates_get,
                    'available_elements': available_elements,
                    'persisted_file_name': (request.session.get(UPLOADED_FILE_SESSION_KEY) or {}).get('name'),
                })
                last_params = request.session.get('classify_last_params') or {}
                if last_params:
                    context['form'] = _build_classify_form(
                        selected_model_type,
                        initial=last_params,
                        object_name=last_params.get("supernova_name") or None,
                    )
                # An overlay re-render classifies nothing, so the result line
                # and the epoch control come back from the session rather than
                # from a fresh lookup -- the researcher sees the same spectrum
                # named on every render of that result.
                held = request.session.get("classify_spectrum_provenance") or {}
                if held:
                    epoch_records = candidate_records_for_name(
                        last_params.get("supernova_name")
                    )
                    context.update(
                        {
                            "spectrum_provenance": held.get("provenance") or {},
                            "redshift_from_source": bool(
                                held.get("redshift_from_source")
                            ),
                            "show_epoch_control": len(epoch_records) > 1,
                            "preserved_fields": held.get("preserved_fields") or [],
                        }
                    )
                return render(request, 'astrodash/classify.html', context)
            # Fall through to normal render if no overlays or restore failed

    if request.method == 'POST':
        if form.is_valid():
            uploaded_file = form_files.get('file') if form_files else None
            supernova_name = form.cleaned_data.get('supernova_name')

            # Use model from session, not form (form model field only affects validation)
            model_type = selected_model_type
            logger.info(
                "Classify: using model_type=%s, user_model_id=%s",
                model_type,
                selected_model_id,
            )

            # Prepare params for services
            params = {
                'smoothing': form.cleaned_data['smoothing'],
                'minWave': form.cleaned_data['min_wave'],
                'maxWave': form.cleaned_data['max_wave'],
                'knownZ': form.cleaned_data['known_z'],
                'zValue': form.cleaned_data['redshift'],
                'modelType': model_type if model_type != 'user_uploaded' else 'transformer',  # Fallback for display
            }
            default_form = ClassifyForm()
            default_params = {
                'smoothing': default_form.fields['smoothing'].initial,
                'minWave': default_form.fields['min_wave'].initial,
                'maxWave': default_form.fields['max_wave'].initial,
                'knownZ': bool(default_form.fields['known_z'].initial),
                'zValue': default_form.fields['redshift'].initial,
            }

            current_source_key = None
            # Whether this classification keeps a re-run copy at all: a file
            # over the size cap classifies once and leaves nothing behind.
            hold_copies = True
            if supernova_name:
                current_source_key = f"object:{supernova_name.strip().lower()}"
                # Source switched to object lookup; discard the uploaded file's copy.
                _discard_uploaded_file(request.session)
            elif uploaded_file:
                if injected_cached_file:
                    current_source_key = injected_source_key
                else:
                    upload_name = getattr(uploaded_file, 'name', 'uploaded_spectrum.dat')
                    upload_type = getattr(uploaded_file, 'content_type', None) or 'application/octet-stream'
                    file_bytes = uploaded_file.read()
                    uploaded_file.seek(0)
                    file_hash = hashlib.sha256(file_bytes).hexdigest()
                    current_source_key = f"file:{file_hash}"
                    _discard_uploaded_file(request.session)
                    hold_copies = (
                        len(file_bytes) <= get_settings().upload_copy_max_bytes
                    )
                    copy_key = (
                        _hold_upload_copy(
                            {"content": file_bytes, "source_key": current_source_key}
                        )
                        if hold_copies
                        else None
                    )
                    if copy_key:
                        request.session[UPLOADED_FILE_SESSION_KEY] = {
                            "key": copy_key,
                            "name": upload_name,
                            "content_type": upload_type,
                        }

            # Which epoch to classify, and whether this is a by-name lookup at
            # all: a submission carrying both a file and a name prefers the
            # file, exactly as the seam does.
            by_name_lookup = bool(supernova_name) and not uploaded_file
            chosen_epoch_id = (
                form.cleaned_data.get("source_spectrum_id") or None
                if by_name_lookup
                else None
            )
            redshift_from_source = False
            # What the source held for this spectrum, used or not; recorded in
            # the session so the next submission can tell an opt-out from a
            # first lookup.
            source_redshift = None

            previous_source_key = request.session.get('classify_input_source_key')
            source_changed = bool(
                previous_source_key and current_source_key and current_source_key != previous_source_key)
            if source_changed:
                params.update(default_params)
            request.session['classify_input_source_key'] = current_source_key

            try:
                # Reuse the service logic
                spectrum_service = get_spectrum_service()
                processing_service = get_spectrum_processing_service()
                classification_service = get_classification_service()

                # 1. Read Spectrum
                # If file is provided, use it. Otherwise use supernova_name
                spectrum = async_to_sync(spectrum_service.get_spectrum_data)(
                    file=uploaded_file,
                    object_name=supernova_name,
                    source_spectrum_id=chosen_epoch_id,
                )

                if by_name_lookup:
                    # The source's redshift populates the field and sets the
                    # known-redshift flag (R9), and keeps doing so across an
                    # epoch switch while the researcher has not edited it
                    # (R10). A value they typed instead is theirs: it is used
                    # as submitted and no longer attributed to the source.
                    source_redshift = _source_redshift(spectrum)
                    submitted_redshift = form.cleaned_data.get("redshift")
                    # What the field carries is only the researcher's when they
                    # put it there. A new designation makes everything in the
                    # form stale (the other settings were reset above for the
                    # same reason), and a field still holding the value the last
                    # lookup filled in is the previous object's or the previous
                    # epoch's -- neither may stand in for this spectrum's.
                    attributed_redshift = _attributed_source_redshift(request.session)
                    unedited = (
                        source_changed
                        or submitted_redshift is None
                        or submitted_redshift == source_redshift
                        or (
                            attributed_redshift is not None
                            and submitted_redshift == attributed_redshift
                        )
                    )
                    # Auto-filled, labelled, overridable -- and clearing the
                    # field or unchecking Known Redshift is one of the ways to
                    # override it (R10). The label has already disclosed where
                    # the value came from, so a researcher who removes it is
                    # making an informed choice and it is not written back over
                    # them. The opt-out is only legible against a page that had
                    # already been offered the source's value: a first lookup
                    # submits the same empty box and unchecked box, and must
                    # still be filled in (R9). A new designation resets the form
                    # (above), so nothing is read back across one.
                    opted_out = (
                        not source_changed
                        and _offered_source_redshift(request.session) is not None
                        and form.redshift_controls_submitted
                        and (form.redshift_cleared or form.known_redshift_unchecked)
                    )
                    if opted_out:
                        params["zValue"] = None
                        params["knownZ"] = False
                        logger.info(
                            "Classifying %s without a redshift: the source's "
                            "value was declined on this submission",
                            supernova_name,
                        )
                    elif source_redshift is not None and unedited:
                        params["zValue"] = source_redshift
                        params["knownZ"] = True
                        redshift_from_source = True
                    # The form left this gate to run here, after resolution,
                    # so the field is judged against the resolved redshift
                    # rather than the empty submitted one. Nothing substitutes
                    # zero for a redshift the source does not record (R11).
                    if form.redshift_required_deferred and params["zValue"] is None:
                        form.add_error("redshift", REDSHIFT_REQUIRED_MESSAGE)
                        # The report region is where focus lands after a by-name
                        # submit and what the live region announces, so the
                        # refusal is reported there as well as on the field it
                        # is about. Without it focus arrives on an empty region
                        # and the only message sits in the sidebar form, out of
                        # the way of anyone who cannot see the whole page.
                        context["lookup_refusal"] = {
                            "kind": "redshift_required",
                            "message": REDSHIFT_REQUIRED_MESSAGE,
                        }
                        context["by_name_submitted"] = True
                        return render(request, "astrodash/classify.html", context)

                # 2. Process Spectrum
                processed = async_to_sync(processing_service.process_spectrum_with_params)(
                    spectrum=spectrum,
                    params=params,
                )

                # 3. Classify
                classification = async_to_sync(classification_service.classify_spectrum)(
                    spectrum=processed,
                    model_type=model_type,
                    user_model_id=selected_model_id,
                    params=params,
                )

                # Wavelength range for plot customization (element lines, etc.)
                plot_wave_min = float(min(processed.x)) if hasattr(processed, 'x') and len(processed.x) else None
                plot_wave_max = float(max(processed.x)) if hasattr(processed, 'x') and len(processed.x) else None

                # Workaround for template filter issue: Format in view
                formatted_results = _format_results(classification.results)

                # Display name for "Model Used": user model name or classification type
                display_model_type = (
                    selected_model_display
                    if (classification.model_type == 'user_uploaded' and selected_model_display)
                    else classification.model_type
                )
                # Capability gates come from the classified model's definition
                # (DASH today). A user-uploaded model has no definition -> gates off.
                classified_def = get_definition(classification.model_type)

                # Template overlays only available for models that support them
                # (templates are DASH-specific).
                show_templates_section = bool(
                    classified_def and classified_def.supports_template_overlays
                )
                _annotate_best_match_template_variant_counts(formatted_results, show_templates_section)

                # Store the embedding in session for "Find Twins" only when the
                # classified model declares the twins surface (the declared
                # list is the sole authority, R31) and the embedding is present.
                if (classified_def is not None
                        and SURFACE_DASH_TWINS in classified_def.surfaces
                        and isinstance(classification.results.get('embedding'), list)
                        and len(classification.results['embedding']) == 1024):
                    request.session['classify_dash_embedding'] = classification.results['embedding']
                else:
                    request.session.pop('classify_dash_embedding', None)
                twins_designation = getattr(spectrum, "object_designation", None)
                if by_name_lookup and isinstance(twins_designation, str) and twins_designation:
                    request.session['classify_twins_designation'] = twins_designation
                else:
                    request.session.pop('classify_twins_designation', None)

                # Keep the processed arrays for "Apply overlays" re-renders and
                # the twins overlay (so we don't re-run classification), in the
                # re-run copy rather than the session.
                _discard_processed_copy(request.session)
                request.session.pop(LEGACY_PROCESSED_SESSION_KEY, None)
                processed_key = (
                    _hold_upload_copy(
                        {
                            "x": [float(v) for v in getattr(processed, "x", [])],
                            "y": [float(v) for v in getattr(processed, "y", [])],
                        }
                    )
                    if hold_copies
                    else None
                )
                if processed_key:
                    request.session[PROCESSED_COPY_SESSION_KEY] = processed_key
                request.session['classify_results'] = formatted_results
                request.session['classify_model_type'] = display_model_type
                request.session['classify_show_templates_section'] = show_templates_section
                request.session['classify_plot_wave_min'] = plot_wave_min
                request.session['classify_plot_wave_max'] = plot_wave_max
                request.session['classify_last_params'] = {
                    'supernova_name': supernova_name,
                    'smoothing': params['smoothing'],
                    'min_wave': params['minWave'],
                    'max_wave': params['maxWave'],
                    'known_z': params['knownZ'],
                    'redshift': params['zValue'],
                    "source_spectrum_id": _source_spectrum_id(spectrum),
                }

                epoch_records = (
                    candidate_records_for_name(supernova_name) if by_name_lookup else []
                )
                provenance = (
                    _spectrum_provenance(spectrum, epoch_records, chosen_epoch_id)
                    if by_name_lookup
                    else {}
                )
                preserved_fields = (
                    _preserved_classify_fields(
                        classify_model_field_value, supernova_name, params
                    )
                    if by_name_lookup
                    else []
                )
                if provenance:
                    request.session["classify_spectrum_provenance"] = {
                        "provenance": provenance,
                        "redshift_from_source": redshift_from_source,
                        "source_redshift": (
                            float(source_redshift)
                            if source_redshift is not None
                            else None
                        ),
                        "preserved_fields": preserved_fields,
                    }
                else:
                    request.session.pop("classify_spectrum_provenance", None)

                # Overlay state from POST (when user clicked Apply in Customize modal), else empty
                overlay_elements = request.POST.getlist('overlay_elements') or []
                overlay_templates = request.POST.getlist('overlay_templates') or []  # sn_type|age_bin or |variant_index

                # Build overlay data and plot
                element_lines_data = []
                template_spectra_data = []
                if overlay_elements or overlay_templates:
                    line_svc = get_line_list_service()
                    wave_min_s = plot_wave_min
                    wave_max_s = plot_wave_max
                    if wave_min_s is not None and wave_max_s is not None:
                        filtered = line_svc.filter_wavelengths_by_range(wave_min_s, wave_max_s)
                        for el in overlay_elements:
                            if el and el in filtered:
                                element_lines_data.append((el, filtered[el]))
                    if overlay_templates and show_templates_section:
                        template_svc = get_template_analysis_service()
                        for spec in overlay_templates:
                            _append_template_overlay_from_spec(template_svc, spec, template_spectra_data)

                # 4. Generate Plot (with overlays if any)
                plot_script, plot_div = _create_bokeh_plot(
                    processed,
                    element_lines=element_lines_data if element_lines_data else None,
                    template_spectra=template_spectra_data if template_spectra_data else None,
                    wave_min=plot_wave_min,
                    wave_max=plot_wave_max,
                )

                # API base for plot customization (relative path so fetch is same-origin)
                plot_api_base = reverse('astrodash_api:line_list_elements').rsplit('/', 1)[0]
                try:
                    available_elements = get_line_list_service().get_available_elements()
                except Exception:
                    available_elements = []

                context.update({
                    'results': formatted_results,
                    'plot_script': plot_script,
                    'plot_div': plot_div,
                    'model_type': display_model_type,
                    'success': True,
                    'has_dash_embedding': bool(request.session.get('classify_dash_embedding')),
                    'plot_wave_min': plot_wave_min,
                    'plot_wave_max': plot_wave_max,
                    'show_templates_section': show_templates_section,
                    'plot_api_base': plot_api_base,
                    'overlay_elements': overlay_elements,
                    'overlay_templates': overlay_templates,
                    'available_elements': available_elements,
                    'persisted_file_name': (request.session.get(UPLOADED_FILE_SESSION_KEY) or {}).get('name'),
                })
                context.update(
                    {
                        "spectrum_provenance": provenance,
                        "redshift_from_source": redshift_from_source,
                        "show_epoch_control": len(epoch_records) > 1,
                        "preserved_fields": preserved_fields,
                        "by_name_submitted": by_name_lookup,
                    }
                )
                if by_name_lookup:
                    # Rebuilt rather than left bound: the candidate set was
                    # stored by this very lookup, so only a form built after it
                    # offers the other epochs, and the redshift field shows the
                    # value the classification actually ran with.
                    context["form"] = _build_classify_form(
                        selected_model_type,
                        initial={
                            "supernova_name": supernova_name,
                            "smoothing": params["smoothing"],
                            "min_wave": params["minWave"],
                            "max_wave": params["maxWave"],
                            "known_z": params["knownZ"],
                            "redshift": params["zValue"],
                            "source_spectrum_id": provenance.get(
                                "source_spectrum_id", ""
                            ),
                        },
                        object_name=supernova_name,
                    )
                elif source_changed:
                    context['form'] = _build_classify_form(
                        selected_model_type,
                        initial=(
                            {'supernova_name': supernova_name} if supernova_name else None
                        ),
                    )

                # Recorded last, once nothing on the success path can still
                # fail, with the form values as submitted rather than the ones
                # the lookup may have filled in.
                usage_events.record_classification(
                    request,
                    surface=usage_events.SURFACE_UI,
                    model_type=classification.model_type,
                    model_id=selected_model_id,
                    source=(
                        usage_events.SOURCE_BY_NAME
                        if by_name_lookup
                        else usage_events.SOURCE_UPLOAD
                    ),
                    batch=False,
                    submitted=_submitted_classify_fields(form),
                    designation=(
                        getattr(spectrum, "object_designation", None)
                        if by_name_lookup
                        else None
                    ),
                    filename=getattr(uploaded_file, "name", None),
                )

            except AppException as e:
                if not by_name_lookup:
                    messages.error(request, f"Processing Error: {e.message}")
                else:
                    refusal = _by_name_refusal(e)
                    epoch_records = candidate_records_for_name(supernova_name)
                    preserved_fields = _preserved_classify_fields(
                        classify_model_field_value, supernova_name, params
                    )
                    context.update(
                        {
                            "lookup_refusal": refusal,
                            "by_name_submitted": True,
                            # The epoch control rides along with an unusable
                            # spectrum (R21, AE20): resolution succeeded, so
                            # the other epochs are known and one of them can
                            # be classified without the designation being
                            # re-entered.
                            "show_epoch_control": len(epoch_records) > 1,
                            "preserved_fields": preserved_fields,
                        }
                    )
                    if refusal["kind"] == "ambiguous":
                        # Nothing is classified and no further query is made to
                        # render the choice: each listed object resubmits that
                        # exact designation (R19).
                        context["ambiguous_choices"] = [
                            {
                                "designation": item.get("designation", ""),
                                "object_type": item.get("object_type") or "",
                                "redshift": item.get("redshift"),
                                "fields": _preserved_classify_fields(
                                    classify_model_field_value,
                                    item.get("designation", ""),
                                    params,
                                ),
                            }
                            for item in e.objects
                        ]
                    context["form"] = _build_classify_form(
                        selected_model_type,
                        initial={
                            "supernova_name": supernova_name,
                            "smoothing": params["smoothing"],
                            "min_wave": params["minWave"],
                            "max_wave": params["maxWave"],
                            "known_z": params["knownZ"],
                            "redshift": params["zValue"],
                            "source_spectrum_id": chosen_epoch_id or "",
                        },
                        object_name=supernova_name,
                    )
            except Exception as e:
                messages.error(request, f"An unexpected error occurred: {str(e)}")
        else:
            logger.warning(
                "Classify form invalid: errors=%s",
                form.errors.as_json() if form.errors else None,
            )
    return render(request, 'astrodash/classify.html', context)


def batch_process(request):
    """
    Handles batch processing UI.
    Support for both ZIP file uploads and multiple individual file uploads.
    """
    # A scoped session reaches classification only (R24), and a session whose
    # model stopped being selectable is returned to the picker (R35).
    refusal = scoped_flow_refusal(request)
    if refusal is not None:
        return refusal
    stale = revalidate_session_model(request, action='batch')
    if stale is not None:
        return stale

    # Get model selection from session (set by model_selection view)
    selected_model_type = request.session.get('selected_model_type')
    selected_model_id = request.session.get('selected_model_id', None)

    # If no model selected, redirect to model selection
    if selected_model_type is None:
        return HttpResponseRedirect(reverse('astrodash:model_selection') + '?action=batch')

    form = BatchForm(request.POST or None, request.FILES or None)
    context = {
        'form': form,
        # Same policy the classification flow renders on: a model that takes no
        # redshift shows neither redshift control here either.
        'show_redshift_controls': takes_redshift_input(selected_model_type),
    }

    if request.method == 'POST':
        logger.info(
            "Batch UI request received: user=%s, selected_model_type=%s, selected_model_id=%s",
            getattr(request.user, "username", "anonymous"),
            selected_model_type,
            selected_model_id,
        )
        # Manually attach files to form for validation if needed, though form.is_valid handles request.FILES
        # For the 'files' field which uses ClearableFileInput key 'files', we need to check request.FILES.getlist
        files = request.FILES.getlist('files')

        if form.is_valid():
            # This gate is the batch flow's own, separate from the classify
            # form's, but reads the same declared policy: only a model whose
            # definition requires a redshift is refused for missing one.
            has_redshift = (
                getattr(form, 'redshift_broadcast', None) is not None
                or bool(getattr(form, 'redshift_by_filename', None))
            )
            if (redshift_input_policy(selected_model_type) == REDSHIFT_INPUT_REQUIRED
                    and not has_redshift):
                form.add_error('redshift', REDSHIFT_REQUIRED_MESSAGE)
            else:
                try:
                    model_type = selected_model_type
                    z_broadcast = getattr(form, 'redshift_broadcast', None)
                    z_by_filename = getattr(form, 'redshift_by_filename', None) or {}

                    # Prepare params
                    params = {
                        'smoothing': form.cleaned_data['smoothing'],
                        'minWave': form.cleaned_data['min_wave'],
                        'maxWave': form.cleaned_data['max_wave'],
                        'knownZ': form.cleaned_data['known_z'],
                        'zValue': z_broadcast,
                        'zByFilename': z_by_filename,
                        'calculateRlap': form.cleaned_data['calculate_rlap'],
                        'modelType': model_type if model_type != 'user_uploaded' else 'dash',  # Fallback for display
                    }

                    logger.info(
                        "Batch UI parameters: "
                        f'''smoothing={params['smoothing']} '''
                        f'''minWave={params['minWave']} '''
                        f'''maxWave={params['maxWave']} '''
                        f'''knownZ={params['knownZ']} '''
                        f'''zValue={params['zValue']} '''
                        f'''zByFilename={params['zByFilename']} '''
                        f'''calculateRlap={params['calculateRlap']} '''
                        f'''modelType={params['modelType']} '''
                    )

                    batch_service = get_batch_processing_service()

                    zip_file = form.cleaned_data.get('zip_file')

                    results = {}

                    files_to_process = None
                    if zip_file:
                        files_to_process = zip_file
                    elif files:
                        files_to_process = files
                    else:
                        messages.error(request, "Please upload a ZIP file or select multiple files.")
                        return render(request, 'astrodash/batch.html', context)

                    if isinstance(files_to_process, list):
                        logger.info("Batch UI will process %d individual files", len(files_to_process))
                    else:
                        logger.info("Batch UI will process ZIP file: %s", getattr(files_to_process, "name", "unknown"))

                    results = async_to_sync(batch_service.process_batch)(
                        files=files_to_process,
                        params=params,
                        model_type=model_type,
                        model_id=selected_model_id
                    )

                    # Format results for template. Run metadata is attached to
                    # every row so the CSV is self-contained, and also passed
                    # once for the results-page summary.
                    run_metadata = _batch_run_metadata(model_type, params)
                    formatted_results = _format_batch_results(
                        results, params, metadata=run_metadata
                    )
                    logger.info("Batch UI processing completed successfully for %d items", len(formatted_results))
                    context['results'] = formatted_results
                    context['run_metadata'] = run_metadata
                    context['success'] = True

                    # The batch redshift box is free text, so it has its own
                    # field apart from the classify form's numeric redshift.
                    submitted = {
                        'smoothing': form.cleaned_data['smoothing'],
                        'min_wave': form.cleaned_data['min_wave'],
                        'max_wave': form.cleaned_data['max_wave'],
                        'known_z': form.cleaned_data['known_z'],
                        'redshift_text': form.cleaned_data['redshift'],
                        'calculate_rlap': form.cleaned_data['calculate_rlap'],
                    }
                    usage_events.record_batch_classifications(
                        request,
                        results,
                        surface=usage_events.SURFACE_UI,
                        model_type=model_type,
                        model_id=selected_model_id,
                        submitted=submitted,
                    )

                except AppException as e:
                    logger.error("Batch UI processing failed with AppException: %s", e.message)
                    messages.error(request, f"Batch Processing Error: {e.message}")
                except Exception as e:
                    logger.error("Batch UI processing failed with unexpected error", exc_info=True)
                    messages.error(request, f"An unexpected error occurred during batch processing: {str(e)}")

    return render(request, 'astrodash/batch.html', context)


def _batch_input_redshift_display(params):
    """Format submitted batch redshifts for the results banner and CSV fallback.

    A batch-wide redshift stays a number. A per-filename map becomes a
    ``name=value`` list in the order the operator wrote it, so the banner
    shows what was actually submitted. ``None`` when none was given.
    """
    by_filename = params.get('zByFilename') or {}
    if by_filename:
        return ', '.join(f'{name}={value}' for name, value in by_filename.items())
    z = params.get('zValue')
    return None if z is None else z


def _batch_run_metadata(model_type, params, classified_at=None):
    """
    Build the run-level fields attached to a batch result set.

    ``input_redshift`` is the submitted redshift or list of redshifts, or
    ``None`` when none was given. ``model_type`` is the selected model, not the
    display fallback stored on ``params['modelType']``.
    """
    if classified_at is None:
        classified_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    return {
        'classified_at': classified_at,
        'model_type': model_type,
        'smoothing': params.get('smoothing'),
        'min_wave': params.get('minWave'),
        'max_wave': params.get('maxWave'),
        'input_redshift': _batch_input_redshift_display(params),
    }


def _format_batch_results(results, params, metadata=None):
    """
    Format batch results for display in the template.

    When ``metadata`` is supplied (classified_at, model_type, smoothing,
    wavelength window, input_redshift), those fields are copied onto every
    row, including error rows, so the CSV download is self-contained.
    Per-spectrum ``input_redshift`` prefers the redshift actually applied to
    that file when the batch service recorded one.
    """
    formatted = {}
    run_fields = dict(metadata) if metadata else {}
    banner_input_redshift = run_fields.pop('input_redshift', None)
    for filename, result in results.items():
        formatted_item = dict(run_fields)

        # Check for error
        if result.get('error'):
            formatted_item['error'] = result['error']
        else:
            # Extract classification data
            classification = result.get('classification', {})
            best_match = classification.get('best_match', {})

            formatted_item['type'] = best_match.get('type', '-')
            formatted_item['age'] = best_match.get('age', '-')

            prob = best_match.get('probability')
            formatted_item['probability'] = f"{prob:.4f}" if prob is not None else '-'

            formatted_item['redshift'] = best_match.get('redshift', '-')

            # RLAP only for models whose definition supports it (Dash today) and
            # only if requested.
            rlap_def = get_definition(params.get('modelType'))
            if rlap_def is not None and rlap_def.supports_rlap and params.get('calculateRlap'):
                formatted_item['rlap'] = best_match.get('rlap', '-')
            else:
                formatted_item['rlap'] = '-'

        if 'applied_redshift' in result:
            formatted_item['input_redshift'] = result.get('applied_redshift')
        else:
            formatted_item['input_redshift'] = banner_input_redshift

        formatted[filename] = formatted_item

    return formatted


def _parse_overlay_template_spec(spec: str):
    """
    Parse overlay_templates entry: 'sn_type|age_bin' or 'sn_type|age_bin|variant_index'.
    If the last segment is all digits, it is treated as a 0-based variant index.
    """
    if not spec or '|' not in spec:
        return None
    parts = spec.split('|')
    if len(parts) < 2:
        return None
    last = parts[-1]
    if last.isdigit():
        sn_type = parts[0]
        age_bin = '|'.join(parts[1:-1])
        variant_index = int(last)
        return sn_type, age_bin, variant_index
    return parts[0], '|'.join(parts[1:]), 0


def _append_template_overlay_from_spec(template_svc, spec, template_spectra_data):
    parsed = _parse_overlay_template_spec(spec)
    if not parsed:
        return
    sn_type, age_bin, variant_index = parsed
    try:
        wave, flux = template_svc.template_handler.get_template_spectrum(
            sn_type, age_bin, variant_index=variant_index
        )
        label = f"{sn_type} {age_bin}"
        if variant_index:
            label = f"{label} (#{variant_index + 1})"
        template_spectra_data.append((label, wave, flux))
    except Exception:
        pass


def _annotate_best_match_template_variant_counts(results: dict, enabled: bool) -> None:
    """Attach template_variant_count to each best match (DASH snInfo row count)."""
    matches = results.get('best_matches') or []
    if not matches:
        return
    if not enabled:
        return
    template_svc = get_template_analysis_service()
    handler = template_svc.template_handler
    for m in matches:
        try:
            n = handler.get_template_variant_count(m['type'], m['age'])
            m['template_variant_count'] = max(1, int(n))
        except Exception:
            m['template_variant_count'] = 1


# Colors for element-line and template overlays (consistent palette)
_PLOT_OVERLAY_COLORS = [
    "#e41a1c", "#377eb8", "#4daf4a", "#984ea3", "#ff7f00",
    "#a65628", "#f781bf", "#999999", "#66c2a5", "#fc8d62",
    "#8da0cb", "#e78ac3", "#a6d854", "#ffd92f", "#e5c494", "#b3b3b3",
]


def _create_bokeh_plot(spectrum, element_lines=None, template_spectra=None, wave_min=None, wave_max=None):
    """
    Creates a Bokeh plot for the spectrum with optional element-line and template overlays.
    element_lines: list of (element_name, list of wavelengths in Å).
    template_spectra: list of (label, x_array, y_array).
    wave_min, wave_max: clip overlays to this wavelength range (from spectrum if None).
    """
    x = getattr(spectrum, 'x', None)
    y = getattr(spectrum, 'y', None)
    if x is None or y is None:
        x, y = [], []
    source = ColumnDataSource(data=dict(x=x, y=y))

    if wave_min is None and len(x):
        wave_min = float(min(x))
    if wave_max is None and len(x):
        wave_max = float(max(x))

    p = figure(
        title="Spectrum",
        x_axis_label='Wavelength (Å)',
        y_axis_label='Flux',
        height=400,
        sizing_mode="stretch_width",
        tools="pan,box_zoom,reset,save",
        x_range=(wave_min, wave_max) if (wave_min is not None and wave_max is not None) else None,
    )

    p.line('x', 'y', source=source, line_width=2, color="#1976d2", legend_label="Observed")

    p.add_tools(HoverTool(
        tooltips=[
            ('Wavelength', '@x{0.0}'),
            ('Flux', '@y{0.00e}'),
        ],
        mode='vline'
    ))

    # Element/ion lines: vertical spans at each wavelength in range; each element gets a distinct color
    # Labels go next to the line (first wavelength in range) instead of in a legend
    if element_lines and wave_min is not None and wave_max is not None:
        y_max = max(y) * 1.02 if y else 0
        for idx, (element_name, wavelengths) in enumerate(element_lines):
            color = _PLOT_OVERLAY_COLORS[idx % len(_PLOT_OVERLAY_COLORS)]
            wls_in_range = [wl for wl in wavelengths if wave_min <= wl <= wave_max]
            for wl in wls_in_range:
                span = Span(location=wl, dimension="height", line_color=color, line_dash="4 4", line_width=1)
                p.add_layout(span)
            if wls_in_range:
                first_wl = wls_in_range[0]
                label = Label(
                    x=first_wl,
                    y=y_max,
                    text=element_name,
                    x_units="data",
                    y_units="data",
                    text_color=color,
                    text_font_size="9pt",
                    text_alpha=0.9,
                    x_offset=4,
                    y_offset=-8,
                )
                p.add_layout(label)

    # Template spectra: extra lines
    if template_spectra:
        for idx, (label, tx, ty) in enumerate(template_spectra):
            if tx is None or ty is None or len(tx) == 0:
                continue
            tx, ty = list(tx), list(ty)
            if wave_min is not None and wave_max is not None:
                filtered = [(wx, wy) for wx, wy in zip(tx, ty) if wave_min <= wx <= wave_max]
                if not filtered:
                    continue
                tx, ty = zip(*filtered)
                tx, ty = list(tx), list(ty)
            color = _PLOT_OVERLAY_COLORS[idx % len(_PLOT_OVERLAY_COLORS)]
            p.line(tx, ty, line_width=2, color=color, legend_label=label)

    p.legend.location = "bottom_center"
    p.legend.orientation = "horizontal"
    p.legend.click_policy = "hide"

    p.background_fill_color = "#f5f5f5"
    p.border_fill_color = "#ffffff"

    return components(p)


def _format_results(results):
    """
    Format results for display in the template to avoid filter issues.
    """
    formatted_matches = []

    # helper to get attributes from dict or object
    def get_attr(obj, attr, default=None):
        if isinstance(obj, dict):
            return obj.get(attr, default)
        return getattr(obj, attr, default)

    # Check if results has best_matches
    best_matches = get_attr(results, 'best_matches', [])

    for match in best_matches:
        # Create a dict representation
        match_dict = {}

        # Extract fields needed for template
        for field in ['type', 'age', 'probability', 'redshift', 'reliable']:
            match_dict[field] = get_attr(match, field)

        # Add formatted probability
        if match_dict['probability'] is not None:
            match_dict['formatted_probability'] = f"{match_dict['probability']:.4f}"
        else:
            match_dict['formatted_probability'] = ""

        formatted_matches.append(match_dict)

    # Classifier output carries numpy scalars (np.bool_, np.float32). The view
    # stores this in request.session, which Django JSON-encodes in
    # SessionMiddleware.process_response -- after the view has returned, where
    # no view-level handler can catch the failure. sanitize_for_json converts
    # them to builtins; views.py already does the same before serializing the
    # REST response.
    return sanitize_for_json({'best_matches': formatted_matches})


# Uploaded-spectrum twins search. Each route is a CSRF-exempt outer view that
# refuses an oversized request before Django parses its body, and installs an
# in-memory upload handler capped at the upload limits, then hands the request
# to a CSRF-protected inner view. Django's CSRF check reads the whole body, so
# the limits must be in place before it runs. Uploaded spectra are never
# written to disk or kept after the response.


def _upload_too_large(message: str) -> JsonResponse:
    return JsonResponse({"error": message}, status=413)


def _bounded_upload(inner):
    """Wrap an upload view so its limits apply before the body is read."""
    protected = csrf_protect(inner)

    @csrf_exempt
    @require_POST
    def outer(request):
        limits = UploadLimits.from_settings()
        refusal = declared_length_refusal(request, limits)
        if refusal:
            return _upload_too_large(refusal)
        request.upload_handlers = [CappedMemoryUploadHandler(request, limits)]
        gate = UploadGate(request.COOKIES.get(django_settings.CSRF_COOKIE_NAME))
        held = gate.enter()
        if held == "browser":
            return JsonResponse(
                {"error": "Your previous upload is still running; wait for it to finish"},
                status=409,
            )
        if held == "busy":
            return JsonResponse(
                {"error": "The service is busy with other uploads; retry shortly"},
                status=503,
            )
        try:
            return protected(request, limits)
        finally:
            gate.exit()

    outer.__name__ = inner.__name__
    outer.__doc__ = inner.__doc__
    return outer


def _uploaded_files(request):
    """Return the parsed upload as (name, file) pairs, or a refusal response."""
    files = request.FILES.getlist("spectra")
    refusal = getattr(request, REFUSAL_ATTRIBUTE, None)
    if refusal:
        return None, _upload_too_large(refusal)
    if not files:
        return None, JsonResponse({"error": "Select at least one spectrum file"}, status=400)
    return [(f.name, f) for f in files], None


def _twins_upload_preflight(request, limits):
    """Read each file (including ZIP members) and return per-file metadata preview."""
    from astrodash.daep_upload_runtime import preview

    files, refused = _uploaded_files(request)
    if refused:
        return refused
    try:
        rows = preview(files, limits)
    except UploadRefused as exc:
        return _upload_too_large(str(exc))
    except (ValueError, RuntimeError, FileNotFoundError, ImportError) as exc:
        return JsonResponse({"error": str(exc)[:600]}, status=422)
    return JsonResponse({"results": rows})


def _twins_upload_match(request, limits):
    """Run per-file DAEP inference without persisting uploaded data."""
    from astrodash.daep_inference import DatasetUnavailable
    from astrodash.daep_upload_runtime import run_uploads

    files, refused = _uploaded_files(request)
    if refused:
        return refused
    dataset = request.POST.get("dataset", daep_bundle.DEFAULT_TWINS_DATASET.id)
    try:
        overrides = json.loads(request.POST.get("metadata_overrides", "{}"))
        if not isinstance(overrides, dict) or len(overrides) > 250:
            raise ValueError("Invalid per-file metadata")
        rows = run_uploads(
            files,
            mode=dataset,
            overrides=overrides,
            limits=limits,
        )
    except UploadRefused as exc:
        return _upload_too_large(str(exc))
    except DatasetUnavailable:
        return JsonResponse(
            {"error": "Searching this dataset with your own spectra is not available right now"},
            status=503,
        )
    except (ValueError, KeyError, RuntimeError, ImportError, FileNotFoundError) as exc:
        return JsonResponse({"error": str(exc)[:600]}, status=422)
    matched = sum(r["status"] == "matched" for r in rows)
    usage_events.record_twins_upload(request, dataset, len(rows), matched)
    return JsonResponse({"results": rows, "matched": matched})


twins_upload_preflight = _bounded_upload(_twins_upload_preflight)
twins_upload_match = _bounded_upload(_twins_upload_match)

