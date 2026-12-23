"""REST contract tests: the classify endpoint's object parameter is
source-neutral, and the documentation names it identically.

U8 renames the request parameter that carries an object designation from the
catalogue-specific ``oscRef`` to ``objectName``, with no deprecated alias: the
endpoint answered ``403`` in every deployed environment at the time, so no live consumer can depend on the old name, and the
two documentation files that described it disagreed about its format.

Three things are locked here:

* the view reads ``objectName`` -- the designation reaches the lookup under
  that name and no other (AE17, implementation side; the documentation side
  is checked against the served OpenAPI document in
  ``test_openapi_document.py``);
* a by-name failure answers with the contract's JSON error body and the
  failure's own status rather than an HTML error page (AE7);
* the retired name is not silently accepted -- a request carrying ``oscRef``
  is refused by name.

A further test covers the ``409`` ambiguous-designation body, which carries
the matching objects as a list rather than only inside the message.

A guard scan then proves no file under ``docs/api/`` or ``docs/guides/``
mentions the retired name or the ``osc-`` prefixed identifier format its error
guidance described. ``docs/plans/`` and ``docs/brainstorms/`` are excluded:
the planning artefacts legitimately discuss the retirement.

**The documentation scan is skipped when the ``docs/`` tree is not
reachable.** The suite normally runs inside the app container, whose image is
built from ``app/`` and which bind-mounts only ``app/`` -- the repository's
``docs/`` directory is not present there. The checks therefore bind the
documented name to the implemented one for anyone running the suite from a
checkout, and skip rather than fail where the tree is genuinely absent.

Like ``test_api_model_type``, these tests open the classification switch with
``api_fixtures.classification_open`` so the view body runs, and mock the services where the view body must
complete, so no model weights, database or network access is needed.
"""

import json
import re
import unittest
from pathlib import Path
from typing import List, Optional, Tuple
from unittest.mock import AsyncMock, MagicMock, patch

from django.test import Client, SimpleTestCase
from django.urls import reverse

from astrodash.core.exceptions import AmbiguousDesignationException
from astrodash.infrastructure.wiserep.client import WiserepUnreachableError
from astrodash.tests.api_fixtures import classification_open

#: The source-neutral request parameter that carries an object designation.
OBJECT_PARAM = "objectName"

#: The catalogue-specific parameter it replaces. Kept only to assert its
#: absence; nothing in the request path may accept it.
RETIRED_PARAM = "oscRef"

#: The identifier format the retired parameter's error guidance described.
RETIRED_FORMAT_PATTERN = re.compile(r"osc-", re.IGNORECASE)

#: Documentation trees the guard scans, relative to the repository root.
GUARDED_DOC_DIRS = ("docs/api", "docs/guides")

#: A directory that exists only in a full checkout, not in the app image.
DOCS_MARKER_RELPATH = "docs/api"

#: The keys every entry in the 409 response's ``objects`` list carries. A bare
#: designation asks someone to pick between things they cannot tell apart, so
#: the type and redshift travel with it.
AMBIGUOUS_OBJECT_KEYS = {"designation", "object_type", "redshift"}


def _find_repo_root() -> Optional[Path]:
    """Locate the repository root by its documentation tree.

    Returns:
        The first ancestor directory that holds :data:`DOCS_MARKER_RELPATH`, or
        ``None`` when no ancestor does -- which is the case inside the app
        container, where only ``app/`` is present.
    """
    for candidate in Path(__file__).resolve().parents:
        if (candidate / DOCS_MARKER_RELPATH).is_dir():
            return candidate
    return None


REPO_ROOT = _find_repo_root()
DOCS_SKIP_REASON = (
    f"{DOCS_MARKER_RELPATH} is not reachable from {Path(__file__).resolve()}; "
    "the documentation tree is not present in the app container"
)


def _mock_services() -> Tuple[MagicMock, MagicMock, MagicMock]:
    """Build mocked spectrum/processing/classification services.

    Returns:
        A ``(spectrum_svc, processing_svc, classification_svc)`` tuple whose
        async methods are ``AsyncMock``s returning payloads the classify view
        can serialize.
    """
    processed = MagicMock()
    processed.x = [4000.0, 6000.0, 9000.0]
    processed.y = [1.0, 2.0, 1.0]
    processed.redshift = 0.0

    classification = MagicMock()
    classification.model_type = "dash"
    classification.results = {"best_matches": []}

    spectrum_svc = MagicMock(
        get_spectrum_data=AsyncMock(return_value=MagicMock()),
    )
    processing_svc = MagicMock(
        process_spectrum_with_params=AsyncMock(return_value=processed)
    )
    classification_svc = MagicMock(
        classify_spectrum=AsyncMock(return_value=classification)
    )
    return spectrum_svc, processing_svc, classification_svc


def _scan_docs(root: Path) -> List[str]:
    """Scan the guarded documentation trees for retired-parameter mentions.

    Args:
        root: The repository root holding the ``docs/`` tree.

    Returns:
        A list of ``path:lineno: line`` strings -- one per offending line.
        Empty when every guarded file is clean.
    """
    offenders: List[str] = []
    for relative in GUARDED_DOC_DIRS:
        for path in sorted((root / relative).rglob("*")):
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8")
            for lineno, line in enumerate(text.splitlines(), start=1):
                if RETIRED_PARAM in line or RETIRED_FORMAT_PATTERN.search(line):
                    offenders.append(
                        f"  {path.relative_to(root)}:{lineno}: {line.strip()}"
                    )
    return offenders


class ObjectParameterContractTests(SimpleTestCase):
    """The view reads ``objectName``, and no alias for the old name remains."""

    def setUp(self) -> None:
        self.client = Client()
        self.url = reverse("astrodash_api:process_spectrum")

    def _post(self, data: dict, spectrum_svc: Optional[MagicMock] = None):
        """POST to the classify endpoint with writes enabled and services mocked.

        Args:
            data: The multipart form fields to send.
            spectrum_svc: An override for the spectrum service, so a test can
                supply one whose lookup fails.

        Returns:
            A ``(response, spectrum_svc)`` tuple.
        """
        mocked_spectrum, processing_svc, classification_svc = _mock_services()
        spectrum_svc = spectrum_svc or mocked_spectrum
        with classification_open(), patch(
            "astrodash.views.get_spectrum_service", return_value=spectrum_svc
        ), patch(
            "astrodash.views.get_spectrum_processing_service",
            return_value=processing_svc,
        ), patch(
            "astrodash.views.get_classification_service",
            return_value=classification_svc,
        ):
            return self.client.post(self.url, data=data), spectrum_svc

    def test_view_reads_the_source_neutral_object_parameter(self) -> None:
        """AE17: a designation sent as ``objectName`` reaches the lookup."""
        params = json.dumps({"modelType": "dash", OBJECT_PARAM: "2002er"})
        resp, spectrum_svc = self._post({"params": params})

        self.assertEqual(resp.status_code, 200)
        spectrum_svc.get_spectrum_data.assert_awaited_once()
        self.assertEqual(
            spectrum_svc.get_spectrum_data.await_args.kwargs["object_name"],
            "2002er",
        )

    def test_by_name_failure_returns_the_json_error_envelope(self) -> None:
        """AE7: an unreachable source answers in JSON, not as an HTML page."""
        failing = MagicMock(
            get_spectrum_data=AsyncMock(
                side_effect=WiserepUnreachableError(
                    "export for '2002er' exceeded the 120-second deadline"
                )
            ),
        )
        params = json.dumps({"modelType": "dash", OBJECT_PARAM: "2002er"})
        resp, _ = self._post({"params": params}, spectrum_svc=failing)

        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp["Content-Type"], "application/json")
        self.assertIn("WISeREP", resp.json()["message"])
        self.assertEqual(resp.json()["code"], "source_unavailable")

    def test_ambiguous_designation_returns_the_matching_objects(self) -> None:
        """The 409 body carries a machine-readable list of the matches.

        ``AmbiguousDesignationException`` holds the matching objects, and the
        documented contract promises them in the response, so a client can
        offer the choice without parsing designations back out of ``detail``.
        """
        matches = (
            {"designation": "SN 2002ea", "object_type": "SN Ia", "redshift": 0.0279},
            {"designation": "SN 2002eb", "object_type": "", "redshift": None},
        )
        failing = MagicMock(
            get_spectrum_data=AsyncMock(
                side_effect=AmbiguousDesignationException("2002e", matches)
            ),
        )
        params = json.dumps({"modelType": "dash", OBJECT_PARAM: "2002e"})
        resp, _ = self._post({"params": params}, spectrum_svc=failing)

        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp["Content-Type"], "application/json")
        body = resp.json()
        self.assertIn("matches more than one object", body["message"])
        self.assertEqual(len(body["objects"]), 2)
        for entry in body["objects"]:
            self.assertEqual(set(entry), AMBIGUOUS_OBJECT_KEYS)
        self.assertEqual(
            [entry["designation"] for entry in body["objects"]],
            ["SN 2002ea", "SN 2002eb"],
        )
        self.assertEqual(body["objects"][0]["object_type"], "SN Ia")
        self.assertEqual(body["objects"][0]["redshift"], 0.0279)
        self.assertEqual(body["objects"][1]["object_type"], "")
        self.assertIsNone(body["objects"][1]["redshift"])

    def test_retired_parameter_is_not_accepted(self) -> None:
        """The old name is refused by name, not read as a designation.

        No alias remains (KTD9), and an unknown ``params`` key is refused
        rather than ignored, so a request carrying ``oscRef`` names it back to
        the caller. The services are deliberately not mocked here: an alias
        would otherwise be hidden behind a stub.
        """
        params = json.dumps({"modelType": "dash", RETIRED_PARAM: "2002er"})
        with classification_open():
            resp = self.client.post(self.url, data={"params": params})

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp["Content-Type"], "application/json")
        body = resp.json()
        self.assertEqual(body["code"], "unsupported_parameter")
        self.assertEqual(body["param"], f"params.{RETIRED_PARAM}")


class RetiredObjectParameterDocGuardTests(SimpleTestCase):
    """No API or guide documentation may reintroduce the retired parameter."""

    @unittest.skipIf(REPO_ROOT is None, DOCS_SKIP_REASON)
    def test_no_guarded_doc_mentions_the_retired_parameter(self) -> None:
        offenders = _scan_docs(REPO_ROOT)
        self.assertFalse(
            offenders,
            f"Found the retired {RETIRED_PARAM!r} parameter or its 'osc-' "
            f"prefixed identifier format in API documentation. The object "
            f"parameter is {OBJECT_PARAM!r} and carries a WISeREP "
            f"designation:\n" + "\n".join(offenders),
        )

    def test_guard_flags_a_reintroduced_mention(self) -> None:
        """The guard's rule fires on a regression and passes the new name.

        Proven without the tree, so it holds in the container too: a future
        edit cannot weaken the rule to a no-op unnoticed.
        """
        retired_row = "| `oscRef` | String | - | SN name on the catalogue |"
        self.assertTrue(
            RETIRED_PARAM in retired_row or RETIRED_FORMAT_PATTERN.search(retired_row)
        )
        self.assertTrue(RETIRED_FORMAT_PATTERN.search("ensure it uses osc-<object>-0"))

        current_row = "| `objectName` | String | - | Object designation |"
        self.assertNotIn(RETIRED_PARAM, current_row)
        self.assertIsNone(RETIRED_FORMAT_PATTERN.search(current_row))
