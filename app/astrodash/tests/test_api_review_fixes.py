"""Refusals the first review of the reopened routes found outside the contract."""

import json
import os
from unittest import mock

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

from astrodash import views
from astrodash.api import guard
from astrodash.tests.api_fixtures import ClassifyServices, classification_open

CLASSIFY = reverse("astrodash_api:process_spectrum")
REDSHIFT = reverse("astrodash_api:estimate_redshift")


def redshift_service(result):
    return mock.patch(
        "astrodash.views.get_redshift_service",
        return_value=mock.MagicMock(
            estimate_redshift_from_spectrum=mock.AsyncMock(return_value=result)
        ),
    )


def post_redshift(client):
    return client.post(
        REDSHIFT,
        data={
            "file": SimpleUploadedFile("sn.dat", b"4000 1\n4001 1\n"),
            "sn_type": "Zz",
            "age_bin": "2 to 6",
        },
    )


class MalformedBodyTests(SimpleTestCase):
    def test_a_multipart_body_with_no_boundary_answers_in_the_contract(self):
        with classification_open(), ClassifyServices() as services:
            for url in (CLASSIFY, REDSHIFT):
                response = self.client.post(
                    url, data=b"garbage", content_type="multipart/form-data"
                )
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response["Content-Type"], "application/json")
                self.assertEqual(response.json()["code"], "invalid_parameter")
        services.classification.classify_spectrum.assert_not_called()

    def test_a_non_numeric_content_length_is_refused(self):
        request = RequestFactory().post(
            CLASSIFY, data={"params": json.dumps({"modelType": "dash"})}
        )
        request.META["CONTENT_LENGTH"] = "abc"
        with classification_open(), ClassifyServices() as services:
            response = views.process_spectrum(request)
        self.assertEqual(response.status_code, 411)
        self.assertEqual(json.loads(response.content)["code"], "length_required")
        services.spectrum.get_spectrum_data.assert_not_called()


class RedshiftOutcomeTests(SimpleTestCase):
    def test_a_type_and_age_with_no_templates_is_a_bad_parameter(self):
        with classification_open(), redshift_service(
            {"outcome": "no_templates", "estimated_redshift": None}
        ):
            response = post_redshift(self.client)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["code"], "invalid_parameter")
        self.assertEqual(response.json()["param"], "sn_type")

    def test_a_server_side_failure_is_an_internal_error(self):
        with classification_open(), redshift_service(
            {
                "outcome": "error",
                "estimated_redshift": None,
                "message": "Redshift estimation failed: /mnt/data/templates.npz",
            }
        ):
            response = post_redshift(self.client)
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["code"], "internal_error")
        self.assertNotIn("templates.npz", response.content.decode())

    def test_a_success_does_not_return_the_outcome_marker(self):
        with classification_open(), redshift_service(
            {
                "outcome": "estimated",
                "estimated_redshift": 0.05,
                "estimated_redshift_error": 0.01,
            }
        ):
            response = post_redshift(self.client)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("outcome", response.json())


class LeaseOwnershipTests(SimpleTestCase):
    def test_a_release_never_frees_a_lease_another_request_now_holds(self):
        with classification_open():
            first = guard.SlotLeases()
            self.assertIsNone(first.acquire())
            # The first request's leases expire; a second request takes them.
            for key in list(first.held):
                cache.delete(key)
            second = guard.SlotLeases()
            self.assertIsNone(second.acquire())
            first.release()
            for key in second.held:
                self.assertEqual(cache.get(key), second.token)
            second.release()
            for key in second.held:
                self.assertIsNone(cache.get(key))


class ModelIdTests(SimpleTestCase):
    def test_a_model_id_that_is_not_a_uuid_is_refused_before_any_lookup(self):
        with classification_open(), ClassifyServices() as services:
            response = self.client.post(
                CLASSIFY,
                data={"params": json.dumps({}), "model_id": "../../etc/passwd"},
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["param"], "model_id")
        services.spectrum.get_spectrum_data.assert_not_called()
        services.classification.classify_spectrum.assert_not_called()
