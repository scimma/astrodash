"""The classify page's re-run copy lives in a memory cache, not the session.

The page keeps the uploaded file and its processed arrays so a researcher can
re-run with other settings, or re-render overlays, without uploading again.
That copy is held only in the ``upload_copies`` cache, for a bounded time; the
session, a Postgres row the nightly dump includes, keeps only a random key and
the file's name and type. When the copy is gone the page asks for the file
again. Only the processing and classification services are stubbed.
"""

import json
from unittest.mock import AsyncMock, MagicMock, patch

from django.contrib.sessions.models import Session
from django.core.cache import caches
from django.core.cache.backends.locmem import LocMemCache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from astrodash.config.settings import get_settings

# A marker that appears in the uploaded file and nowhere else, and processed
# values that appear in the arrays and nowhere else.
FILE_MARKER = "UPLOADCOPYMARKER"
FILE_BYTES = (f"# {FILE_MARKER}\n" + "4000 1.0\n5000 2.0\n6000 1.5\n").encode()
PROCESSED_X = [4123.25, 5123.25, 6123.25]
PROCESSED_Y = [0.3125, 0.6875, 0.4375]


class FailingWriteCache(LocMemCache):
    """A cache whose every write fails, as a full or unmounted volume would."""

    def set(self, *args, **kwargs):
        """Refuse the write.

        Raises:
            OSError: Always.
        """
        raise OSError("upload copy cache unavailable")


def _caches(copy_backend: str = "django.core.cache.backends.locmem.LocMemCache"):
    """Build a CACHES setting with separate default and copy caches.

    Args:
        copy_backend: The backend for the ``upload_copies`` alias.

    Returns:
        The CACHES mapping.
    """
    return {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "upload-copy-tests-default",
        },
        "upload_copies": {
            "BACKEND": copy_backend,
            "LOCATION": "upload-copy-tests-copies",
        },
    }


FORM = {"model": "dash", "smoothing": 0, "min_wave": 3500, "max_wave": 10000}


class _ClassifyPageTestCase(TestCase):
    """Drives the classify page with the spectrum services stubbed."""

    def setUp(self):
        caches["default"].clear()
        caches["upload_copies"].clear()
        session = self.client.session
        session["selected_model_type"] = "dash"
        session.save()
        self.file_reads = []
        spectrum = MagicMock(object_designation=None)

        async def read_spectrum(file=None, **kwargs):
            self.file_reads.append(None if file is None else file.read())
            return spectrum

        self.spectrum_service = MagicMock(get_spectrum_data=read_spectrum)
        processed = MagicMock()
        processed.x = list(PROCESSED_X)
        processed.y = list(PROCESSED_Y)
        classification = MagicMock()
        classification.model_type = "dash"
        classification.results = {"best_matches": [], "embedding": [0.0] * 1024}
        self.classification_service = MagicMock(
            classify_spectrum=AsyncMock(return_value=classification)
        )
        processing = MagicMock(
            process_spectrum_with_params=AsyncMock(return_value=processed)
        )
        for name, value in (
            ("get_spectrum_service", self.spectrum_service),
            ("get_spectrum_processing_service", processing),
            ("get_classification_service", self.classification_service),
        ):
            patcher = patch(f"astrodash.ui_views.{name}", return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _post(self, payload: bytes = FILE_BYTES, **overrides):
        """Submit the classify form, with a file unless ``payload`` is empty.

        Args:
            payload: The file's bytes; empty submits no file.
            **overrides: Form fields to change.

        Returns:
            The response.
        """
        data = dict(FORM, **overrides)
        if payload:
            data["file"] = SimpleUploadedFile("sample.dat", payload, "text/plain")
        return self.client.post(reverse("astrodash:classify"), data=data)

    def _stored_session(self) -> dict:
        """Read the session back from its database row.

        Returns:
            The decoded session data.
        """
        row = Session.objects.get(session_key=self.client.session.session_key)
        return row.get_decoded()

    def _copy_entries(self) -> dict:
        """List what the copy cache holds.

        Returns:
            The cache's keys mapped to their values.
        """
        copies = caches["upload_copies"]
        return {key: copies.get(key) for key in self._raw_keys(copies)}

    @staticmethod
    def _raw_keys(cache) -> list:
        """Return the unprefixed keys a local-memory cache holds.

        Args:
            cache: A LocMemCache.

        Returns:
            The keys as callers passed them.
        """
        return [key.split(":", 2)[2] for key in cache._cache]


@override_settings(CACHES=_caches())
class UploadCopyTests(_ClassifyPageTestCase):
    """The re-run copy is cached, re-used, expired and discarded as documented."""

    def test_session_row_holds_neither_the_file_nor_the_arrays(self):
        response = self._post()

        self.assertEqual(response.status_code, 200)
        stored = self._stored_session()
        held = stored.get("classify_uploaded_file")
        self.assertEqual(held["name"], "sample.dat")
        self.assertEqual(held["content_type"], "text/plain")
        self.assertNotIn("content_b64", held)
        self.assertNotIn("classify_processed", stored)
        encoded = json.dumps(stored)
        self.assertNotIn(FILE_MARKER, encoded)
        # The plot's wavelength range (the arrays' ends) is a computed value
        # that stays; an interior point appears only in the arrays.
        self.assertNotIn(str(PROCESSED_X[1]), encoded)
        self.assertNotIn(str(PROCESSED_Y[1]), encoded)
        # The values computed from the upload stay where they were.
        self.assertIn("classify_dash_embedding", stored)
        self.assertIn("classify_results", stored)

    def test_resubmission_without_a_file_reruns_from_the_cached_copy(self):
        self._post()

        response = self._post(payload=b"", smoothing=3)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["success"])
        self.assertEqual(self.file_reads, [FILE_BYTES, FILE_BYTES])
        params = self.classification_service.classify_spectrum.await_args.kwargs
        self.assertEqual(params["params"]["smoothing"], 3)

    def test_overlay_rerender_and_twins_read_the_cached_arrays(self):
        self._post()

        overlay = self.client.get(reverse("astrodash:classify"), {"overlay_apply": "1"})
        self.assertTrue(overlay.context["success"])
        twins_service = MagicMock()
        twins_service.find_twins.return_value = {"twin_indices": []}
        with patch(
            "astrodash.ui_views.get_twins_search_service", return_value=twins_service
        ):
            twins = self.client.get(reverse("astrodash:twins_search"))

        self.assertEqual(
            twins.json()["user_spectrum"], {"wave": PROCESSED_X, "flux": PROCESSED_Y}
        )

    def test_after_the_copy_expires_the_page_asks_for_the_file(self):
        self._post()
        caches["upload_copies"].clear()

        response = self._post(payload=b"", smoothing=3)

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context.get("success", False))
        self.assertTrue(response.context["form"].errors)
        self.assertIsNone(response.context["persisted_file_name"])
        self.assertEqual(len(self.file_reads), 1)
        self.assertNotIn("classify_uploaded_file", self._stored_session())

    def test_copy_is_written_with_the_configured_expiry(self):
        with patch("django.core.cache.backends.locmem.time.time", return_value=1000.0):
            self._post()

        copies = caches["upload_copies"]
        expiries = set(copies._expire_info.values())
        self.assertEqual(expiries, {1000.0 + get_settings().upload_copy_ttl_seconds})
        self.assertEqual(get_settings().upload_copy_ttl_seconds, 3600)

    def test_file_over_the_size_limit_classifies_once_and_is_not_cached(self):
        limit = get_settings().upload_copy_max_bytes
        self.assertEqual(limit, 2 * 1024 * 1024)
        oversized = FILE_BYTES + b"0" * (limit - len(FILE_BYTES) + 1)

        response = self._post(payload=oversized)

        self.assertTrue(response.context["success"])
        self.assertEqual(self._copy_entries(), {})
        self.assertNotIn("classify_uploaded_file", self._stored_session())
        again = self._post(payload=b"")
        self.assertTrue(again.context["form"].errors)
        self.assertEqual(len(self.file_reads), 1)

    def test_file_at_the_size_limit_is_cached(self):
        limit = get_settings().upload_copy_max_bytes
        exact = FILE_BYTES + b"0" * (limit - len(FILE_BYTES))

        self._post(payload=exact)
        self._post(payload=b"")

        self.assertEqual(self.file_reads, [exact, exact])

    def test_fresh_page_entry_discards_the_cached_file(self):
        self._post()
        self.assertTrue(self._copy_entries())

        self.client.get(reverse("astrodash:classify"))

        self.assertNotIn("classify_uploaded_file", self._stored_session())
        held_files = [
            value
            for value in self._copy_entries().values()
            if isinstance(value, dict) and "content" in value
        ]
        self.assertEqual(held_files, [])

    def test_switching_to_a_name_lookup_discards_the_cached_file(self):
        self._post()

        self._post(payload=b"", supernova_name="SN 2011fe")

        held_files = [
            value
            for value in self._copy_entries().values()
            if isinstance(value, dict) and "content" in value
        ]
        self.assertEqual(held_files, [])

    def test_ending_the_model_scope_discards_every_cached_copy(self):
        self._post()
        self.assertTrue(self._copy_entries())

        self.client.post(reverse("astrodash:end_model_scope"))

        self.assertEqual(self._copy_entries(), {})
        stored = self._stored_session()
        self.assertFalse([key for key in stored if key.startswith("classify_")])

    def test_a_new_classification_replaces_the_previous_arrays(self):
        self._post()
        self._post(payload=FILE_BYTES + b"7000 1.0\n")

        arrays = [
            value
            for value in self._copy_entries().values()
            if isinstance(value, dict) and "x" in value
        ]
        files = [
            value
            for value in self._copy_entries().values()
            if isinstance(value, dict) and "content" in value
        ]
        self.assertEqual(len(arrays), 1)
        self.assertEqual(len(files), 1)

    def test_copy_goes_to_the_copy_cache_and_never_the_default(self):
        self._post()
        self._post(payload=b"", smoothing=3)

        self.assertEqual(self._raw_keys(caches["default"]), [])
        entries = self._copy_entries()
        self.assertIn(FILE_BYTES, [v.get("content") for v in entries.values()])


@override_settings(
    CACHES=_caches(
        copy_backend="astrodash.tests.test_classify_upload_copy.FailingWriteCache"
    )
)
class FailingCopyCacheTests(_ClassifyPageTestCase):
    """A copy cache that cannot be written does not cost the classification."""

    def test_a_cache_that_raises_on_write_still_returns_the_classification(self):
        response = self._post()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["success"])
        self.assertNotIn("classify_uploaded_file", self._stored_session())
        self.assertNotIn("content_b64", json.dumps(self._stored_session()))


class CopyCacheConfigurationTests(TestCase):
    """The deployed configuration names a second, file-based cache."""

    def test_copy_cache_is_file_based_and_separate_from_default(self):
        from django.conf import settings

        copy_cache = settings.CACHES["upload_copies"]
        self.assertEqual(
            copy_cache["BACKEND"],
            "django.core.cache.backends.filebased.FileBasedCache",
        )
        self.assertNotEqual(
            copy_cache["BACKEND"], settings.CACHES["default"]["BACKEND"]
        )
        self.assertTrue(copy_cache["LOCATION"])
