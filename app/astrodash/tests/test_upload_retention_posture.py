"""An uploaded spectrum is not stored once its answer is returned.

A spectrum submitted through the REST API, the classify page or the batch
service must leave nothing behind: no JSON copy under the storage directory,
no ``astrodash_spectra`` row. Each path is driven through its real entry point
and the real file reader, over a temporary storage directory so any write is
visible. Only the processing and classification steps are stubbed, since they
are not what is under test.
"""

import io
import json
import os
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import List
from unittest.mock import AsyncMock, MagicMock, patch

from asgiref.sync import async_to_sync
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.urls import reverse

from astrodash.domain.services.batch_processing_service import (
    BatchProcessingService,
)
from astrodash.domain.services.spectrum_service import SpectrumService
from astrodash.infrastructure.django_repositories import DjangoSpectrumRepository
from astrodash.infrastructure.storage.file_spectrum_repository import (
    FileSpectrumRepository,
)
from astrodash.models import SpectrumRecord
from astrodash.tests.api_fixtures import classification_open, fresh_caches

WAVELENGTHS = [4000.0 + 100.0 * i for i in range(51)]
FLUXES = [1.0 + 0.01 * i for i in range(51)]


def _two_columns(delimiter: str = " ") -> bytes:
    """Render the sample spectrum as delimited text.

    Args:
        delimiter: The column separator.

    Returns:
        The file's bytes.
    """
    rows = [f"{w}{delimiter}{f}" for w, f in zip(WAVELENGTHS, FLUXES)]
    return ("\n".join(rows) + "\n").encode()


def _csv() -> bytes:
    """Render the sample spectrum as a CSV with a header row.

    Returns:
        The file's bytes.
    """
    rows = ["WAVE,FLUX"] + [f"{w},{f}" for w, f in zip(WAVELENGTHS, FLUXES)]
    return ("\n".join(rows) + "\n").encode()


def _fits() -> bytes:
    """Render the sample spectrum as a FITS binary table.

    Returns:
        The file's bytes.
    """
    from astropy.io import fits

    columns = [
        fits.Column(name="wavelength", format="D", array=WAVELENGTHS),
        fits.Column(name="flux", format="D", array=FLUXES),
    ]
    hdul = fits.HDUList(
        [fits.PrimaryHDU(), fits.BinTableHDU.from_columns(columns, name="SPECTRUM")]
    )
    buffer = io.BytesIO()
    hdul.writeto(buffer)
    return buffer.getvalue()


def _stored_files(root: str) -> List[str]:
    """List every file or directory under a storage directory.

    Args:
        root: The storage directory.

    Returns:
        The relative paths found; empty when nothing was written.
    """
    found = []
    for directory, subdirectories, names in os.walk(root):
        for name in subdirectories + names:
            found.append(os.path.relpath(os.path.join(directory, name), root))
    return found


class ReaderOutputTests(SimpleTestCase):
    """Each reader returns the parsed spectrum for its sample file."""

    def test_each_format_parses_to_the_sample_spectrum(self):
        cases = {
            "sample.lnw": _two_columns(),
            "sample.dat": _two_columns(),
            "sample.txt": _two_columns(","),
            "sample.spec": _two_columns(),
            "sample.csv": _csv(),
            "sample.fits": _fits(),
        }
        with TemporaryDirectory() as tmp:
            repo = FileSpectrumRepository(
                config=SimpleNamespace(
                    storage_dir=tmp, spectrum_file_max_decoded_bytes=16 * 1024 * 1024
                )
            )
            for name, payload in cases.items():
                with self.subTest(file=name):
                    spectrum = repo.get_from_file(SimpleUploadedFile(name, payload))

                    self.assertIsNotNone(spectrum)
                    self.assertEqual(spectrum.file_name, name)
                    self.assertEqual(spectrum.x, WAVELENGTHS)
                    self.assertEqual(spectrum.y, FLUXES)
            self.assertEqual(_stored_files(tmp), [])


@override_settings(CACHES=fresh_caches())
class UploadPostureTests(TransactionTestCase):
    """No entry point that reads an upload stores it."""

    def setUp(self):
        cache.clear()
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.storage_dir = self._tmp.name
        self.spectrum_service = SpectrumService(
            file_repo=FileSpectrumRepository(
                config=SimpleNamespace(
                    storage_dir=self.storage_dir,
                    spectrum_file_max_decoded_bytes=16 * 1024 * 1024,
                )
            ),
            wiserep_repo=MagicMock(),
            db_repo=DjangoSpectrumRepository(),
            candidate_set_repo=MagicMock(),
            wiserep_client=MagicMock(),
        )
        processed = MagicMock()
        processed.x = [4000.0, 6000.0, 9000.0]
        processed.y = [1.0, 2.0, 1.0]
        processed.redshift = 0.0
        classification = MagicMock()
        classification.model_type = "dash"
        classification.results = {"best_matches": [], "embedding": [0.0] * 1024}
        self.processing_service = MagicMock(
            process_spectrum_with_params=AsyncMock(return_value=processed)
        )
        self.classification_service = MagicMock(
            classify_spectrum=AsyncMock(return_value=classification)
        )
        self.rows_before = SpectrumRecord.objects.count()

    def _assert_nothing_stored(self):
        self.assertEqual(_stored_files(self.storage_dir), [])
        self.assertEqual(SpectrumRecord.objects.count(), self.rows_before)

    def test_api_classification_leaves_no_file_and_no_row(self):
        upload = SimpleUploadedFile("sample.dat", _two_columns())
        params = json.dumps({"modelType": "dash"})

        with classification_open(), patch(
            "astrodash.views.get_spectrum_service", return_value=self.spectrum_service
        ), patch(
            "astrodash.views.get_spectrum_processing_service",
            return_value=self.processing_service,
        ), patch(
            "astrodash.views.get_classification_service",
            return_value=self.classification_service,
        ):
            response = self.client.post(
                reverse("astrodash_api:process_spectrum"),
                data={"file": upload, "params": params},
            )

        self.assertEqual(response.status_code, 200, response.content)
        self.classification_service.classify_spectrum.assert_awaited_once()
        self._assert_nothing_stored()

    def test_web_page_classification_leaves_no_file_and_no_row(self):
        session = self.client.session
        session["selected_model_type"] = "dash"
        session.save()
        upload = SimpleUploadedFile("sample.dat", _two_columns())

        with patch(
            "astrodash.ui_views.get_spectrum_service",
            return_value=self.spectrum_service,
        ), patch(
            "astrodash.ui_views.get_spectrum_processing_service",
            return_value=self.processing_service,
        ), patch(
            "astrodash.ui_views.get_classification_service",
            return_value=self.classification_service,
        ):
            response = self.client.post(
                reverse("astrodash:classify"),
                data={
                    "model": "dash",
                    "file": upload,
                    "smoothing": 0,
                    "min_wave": 3500,
                    "max_wave": 10000,
                },
            )

        self.assertEqual(response.status_code, 200)
        self.classification_service.classify_spectrum.assert_awaited_once()
        self._assert_nothing_stored()

    def test_batch_processing_leaves_no_file_and_no_row(self):
        batch = BatchProcessingService(
            spectrum_service=self.spectrum_service,
            classification_service=self.classification_service,
            processing_service=self.processing_service,
        )
        uploads = [
            SimpleUploadedFile("one.dat", _two_columns()),
            SimpleUploadedFile("two.csv", _csv()),
        ]

        results = async_to_sync(batch.process_batch)(uploads, {}, "dash", None)

        self.assertEqual(set(results), {"one.dat", "two.csv"})
        for name, result in results.items():
            self.assertNotIn("error", result, name)
        self._assert_nothing_stored()
