"""The reopened routes end to end, through the guard, with an in-memory cache.

Only the model and WISeREP are stood in for; the guard, the limiter, the
slots, the upload reader and the contract renderer are the real ones.
"""

import json
import os
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from astrodash.domain.models.spectrum import Spectrum
from astrodash.tests.api_fixtures import classification_open

CLASSIFY = reverse("astrodash_api:process_spectrum")
REDSHIFT = reverse("astrodash_api:estimate_redshift")


def spectrum_file() -> SimpleUploadedFile:
    body = "\n".join(f"{4000 + 2 * i} {1.0 + (i % 7) / 10}" for i in range(1500))
    return SimpleUploadedFile("sn.dat", body.encode("ascii"), content_type="text/plain")


def stand_in_classifier():
    outcome = mock.MagicMock()
    outcome.model_type = "dash"
    outcome.results = {"best_matches": [{"type": "Ia-norm", "probability": 0.9}]}
    return mock.patch(
        "astrodash.views.get_classification_service",
        return_value=mock.MagicMock(
            classify_spectrum=mock.AsyncMock(return_value=outcome)
        ),
    )


def by_name_lookup():
    spectrum = Spectrum(
        x=[4000.0 + 2 * i for i in range(1500)],
        y=[1.0] * 1500,
        object_designation="SN 2011fe",
        source_spectrum_id="1",
    )
    service = mock.MagicMock(get_spectrum_data=mock.AsyncMock(return_value=spectrum))
    return mock.patch("astrodash.views.get_spectrum_service", return_value=service)


def stand_in_redshift(z):
    return mock.patch(
        "astrodash.views.get_redshift_service",
        return_value=mock.MagicMock(
            estimate_redshift_from_spectrum=mock.AsyncMock(
                return_value={"estimated_redshift": z, "estimated_redshift_error": 0.01}
            )
        ),
    )


class ReopenedRouteTests(TestCase):
    def post(self, url, address="203.0.113.7", **data):
        return self.client.post(url, data=data, REMOTE_ADDR=address)

    def test_classify_by_file_succeeds_refuses_bad_input_and_limits(self):
        params = json.dumps({"modelType": "dash"})
        with classification_open(), stand_in_classifier(), mock.patch.dict(
            os.environ, {"ASTRODASH_API_RATE_LIMIT_PER_MINUTE": "2"}
        ):
            ok = self.post(CLASSIFY, params=params, file=spectrum_file())
            bad = self.post(
                CLASSIFY, params=params, file=SimpleUploadedFile("sn.xyz", b"nothing")
            )
            limited = self.post(CLASSIFY, params=params, file=spectrum_file())
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual(bad.status_code, 422)
        self.assertEqual(bad.json()["code"], "invalid_spectrum")
        self.assertEqual(limited.status_code, 429)

    def test_classify_by_name_succeeds_refuses_bad_input_and_limits(self):
        with classification_open(), stand_in_classifier(), by_name_lookup(), mock.patch.dict(
            os.environ, {"ASTRODASH_API_RATE_LIMIT_PER_MINUTE": "2"}
        ):
            ok = self.post(
                CLASSIFY,
                params=json.dumps({"modelType": "dash", "objectName": "2011fe"}),
            )
            bad = self.post(
                CLASSIFY, params=json.dumps({"modelType": "dash", "objectName": ""})
            )
            limited = self.post(
                CLASSIFY,
                params=json.dumps({"modelType": "dash", "objectName": "2011fe"}),
            )
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual(bad.json()["code"], "invalid_parameter")
        self.assertEqual(limited.status_code, 429)

    def test_redshift_succeeds_refuses_bad_input_and_limits(self):
        fields = {"sn_type": "Ia", "age_bin": "2 to 6"}
        with classification_open(), stand_in_redshift(0.05), mock.patch.dict(
            os.environ, {"ASTRODASH_API_RATE_LIMIT_PER_MINUTE": "2"}
        ):
            ok = self.post(REDSHIFT, file=spectrum_file(), **fields)
            bad = self.post(REDSHIFT, file=spectrum_file(), sn_type="Ia")
            limited = self.post(REDSHIFT, file=spectrum_file(), **fields)
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual(ok.json()["estimated_redshift"], 0.05)
        self.assertEqual(bad.json()["code"], "invalid_parameter")
        self.assertEqual(limited.status_code, 429)
