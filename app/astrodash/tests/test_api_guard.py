"""An oversized or unsized API classification request is refused before it is read."""

import io
import json
import os
from unittest import mock

import numpy as np
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.files.uploadhandler import StopUpload
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

from astrodash import views
from astrodash.api import guard
from astrodash.infrastructure.storage.file_spectrum_repository import (
    FileSpectrumRepository,
)
from astrodash.tests.api_fixtures import ClassifyServices, classification_open
from astrodash.twins_upload_limits import REFUSAL_ATTRIBUTE, CappedMemoryUploadHandler

CLASSIFY = reverse("astrodash_api:process_spectrum")
REDSHIFT = reverse("astrodash_api:estimate_redshift")


def spectrum_upload(rows: int = 200) -> SimpleUploadedFile:
    body = "\n".join(f"{4000 + i} 1.0" for i in range(rows))
    return SimpleUploadedFile("sn.dat", body.encode("ascii"), content_type="text/plain")


def classify_request(**extra_meta):
    """A multipart classify request built without sending it."""
    request = RequestFactory().post(
        CLASSIFY,
        data={"params": json.dumps({"modelType": "dash"}), "file": spectrum_upload()},
    )
    request.META.update(extra_meta)
    return request


def cap(n: int):
    return mock.patch.dict(os.environ, {"ASTRODASH_API_UPLOAD_MAX_BYTES": str(n)})


class DeclaredLengthTests(SimpleTestCase):
    def test_a_request_declared_over_the_cap_is_refused_before_parsing(self):
        with classification_open(), cap(
            1000
        ), ClassifyServices() as services, mock.patch(
            "astrodash.api.guard.CappedMemoryUploadHandler"
        ) as handler:
            response = self.client.post(
                CLASSIFY,
                data={
                    "params": json.dumps({"modelType": "dash"}),
                    "file": spectrum_upload(),
                },
            )
        self.assertEqual(response.status_code, 413)
        body = response.json()
        self.assertEqual(body["code"], "payload_too_large")
        self.assertIn("1000 bytes", body["message"])
        handler.assert_not_called()
        services.spectrum.get_spectrum_data.assert_not_called()

    def test_a_request_with_no_declared_length_is_refused(self):
        request = classify_request()
        del request.META["CONTENT_LENGTH"]
        with classification_open(), ClassifyServices() as services:
            response = views.process_spectrum(request)
        self.assertEqual(response.status_code, 411)
        self.assertEqual(json.loads(response.content)["code"], "length_required")
        services.spectrum.get_spectrum_data.assert_not_called()

    def test_a_request_exactly_at_the_cap_is_accepted(self):
        request = classify_request()
        length = int(request.META["CONTENT_LENGTH"])
        with classification_open(), cap(length), ClassifyServices() as services:
            response = views.process_spectrum(request)
        self.assertEqual(response.status_code, 200)
        services.classification.classify_spectrum.assert_called_once()

    def test_one_byte_over_the_cap_is_refused(self):
        request = classify_request()
        length = int(request.META["CONTENT_LENGTH"])
        with classification_open(), cap(length - 1), ClassifyServices():
            response = views.process_spectrum(request)
        self.assertEqual(response.status_code, 413)

    def test_redshift_has_the_same_refusals(self):
        with classification_open(), cap(1000):
            over = self.client.post(
                REDSHIFT,
                data={"file": spectrum_upload(), "sn_type": "Ia", "age_bin": "2 to 6"},
            )
        self.assertEqual(over.status_code, 413)
        request = RequestFactory().post(
            REDSHIFT,
            data={"file": spectrum_upload(), "sn_type": "Ia", "age_bin": "2 to 6"},
        )
        del request.META["CONTENT_LENGTH"]
        with classification_open():
            unsized = views.estimate_redshift(request)
        self.assertEqual(unsized.status_code, 411)

    def test_a_second_file_is_refused_by_name(self):
        with classification_open(), ClassifyServices():
            response = self.client.post(
                CLASSIFY,
                data={
                    "params": json.dumps({"modelType": "dash"}),
                    "file": [spectrum_upload(), spectrum_upload()],
                },
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["param"], "file")


class CappedHandlerTests(SimpleTestCase):
    def test_bytes_past_the_cap_stop_the_upload_and_record_the_refusal(self):
        """Fed directly: a real request stream never delivers past its declared length."""
        request = RequestFactory().post(CLASSIFY)
        limits = guard.api_upload_limits()
        handler = CappedMemoryUploadHandler(request, limits)
        handler.new_file("file", "sn.dat", "text/plain", None)
        handler.receive_data_chunk(b"x" * limits.max_request_bytes, 0)
        with self.assertRaises(StopUpload):
            handler.receive_data_chunk(b"x", limits.max_request_bytes)
        self.assertTrue(getattr(request, REFUSAL_ATTRIBUTE))


class FitsDecodedSizeTests(SimpleTestCase):
    def test_a_tile_compressed_fits_under_the_byte_cap_is_refused_undecoded(self):
        from astropy.io import fits

        buffer = io.BytesIO()
        fits.HDUList(
            [
                fits.PrimaryHDU(),
                fits.CompImageHDU(
                    np.zeros((2000, 5000), dtype=np.float64), compression_type="GZIP_1"
                ),
            ]
        ).writeto(buffer)
        raw = buffer.getvalue()
        self.assertLess(len(raw), guard.api_upload_limits().max_request_bytes)
        upload = SimpleUploadedFile("bomb.fits", raw)
        with mock.patch.object(
            fits.CompImageHDU, "data", new_callable=mock.PropertyMock
        ) as data:
            spectrum = FileSpectrumRepository().get_from_file(upload)
        self.assertIsNone(spectrum)
        data.assert_not_called()
