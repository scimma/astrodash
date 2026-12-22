"""Every refusal and error on the converted REST routes has the contract shape.

The shape is the SCiMMA agent response contract's flat error body: ``code``,
``message`` and ``retryable``, plus ``param`` when one parameter is at fault.
The classification services are stand-ins, so no model weights, database or
network are needed.
"""

import json
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from astrodash.api.contract import INTERNAL_MESSAGE
from astrodash.core.exceptions import (
    AmbiguousDesignationException,
    TemplateNotFoundException,
)
from astrodash.tests.api_fixtures import ClassifyServices, classification_open
from astrodash.tests.usage_fixtures import recording_on

CONTRACT_MEMBERS = {"code", "message", "retryable"}


def spectrum_upload(name: str = "sn.dat") -> SimpleUploadedFile:
    body = "\n".join(f"{4000 + i} 1.0" for i in range(200))
    return SimpleUploadedFile(name, body.encode("ascii"), content_type="text/plain")


class ContractShapeTests(SimpleTestCase):
    """Refusals on classify carry a code a program can act on."""

    url = reverse("astrodash_api:process_spectrum")

    def classify(self, params: dict, services: ClassifyServices | None = None):
        services = services or ClassifyServices()
        with classification_open(), services:
            return self.client.post(self.url, data={"params": json.dumps(params)})

    def assertRefusal(self, response, status: int, code: str) -> dict:
        self.assertEqual(response.status_code, status)
        body = response.json()
        self.assertLessEqual(CONTRACT_MEMBERS, set(body))
        self.assertEqual(body["code"], code)
        self.assertNotIn("detail", body)
        return body

    def test_a_missing_model_type_is_refused_in_the_shared_shape(self):
        body = self.assertRefusal(self.classify({}), 400, "invalid_parameter")
        self.assertEqual(body["message"], "modelType is required.")
        self.assertIs(body["retryable"], False)
        self.assertEqual(body["param"], "params.modelType")

    def test_a_misspelled_params_key_is_refused_by_name(self):
        services = ClassifyServices()
        response = self.classify({"modelType": "dash", "smothing": 2}, services)
        body = self.assertRefusal(response, 400, "unsupported_parameter")
        self.assertEqual(body["param"], "params.smothing")
        self.assertIn("smothing", body["message"])
        services.classification.classify_spectrum.assert_not_called()

    def test_a_known_key_with_the_wrong_type_is_refused_by_name(self):
        body = self.assertRefusal(
            self.classify({"modelType": "dash", "knownZ": "yes"}),
            400,
            "invalid_parameter",
        )
        self.assertEqual(body["param"], "params.knownZ")

    def test_an_object_name_over_the_length_bound_is_refused(self):
        body = self.assertRefusal(
            self.classify({"modelType": "dash", "objectName": "x" * 129}),
            400,
            "invalid_parameter",
        )
        self.assertEqual(body["param"], "params.objectName")

    def test_a_number_sent_as_a_decimal_string_is_read_as_a_number(self):
        services = ClassifyServices()
        response = self.classify({"modelType": "dash", "zValue": "0.05"}, services)
        self.assertEqual(response.status_code, 200)
        params = services.processing.process_spectrum_with_params.call_args.kwargs[
            "params"
        ]
        self.assertEqual(params["zValue"], 0.05)

    def test_an_exception_inside_classification_answers_with_a_fixed_message(self):
        services = ClassifyServices()
        services.classification.classify_spectrum.side_effect = RuntimeError(
            "secret path /mnt/astrodash-data/models/weights.pt"
        )
        body = self.assertRefusal(
            self.classify({"modelType": "dash"}, services), 500, "internal_error"
        )
        self.assertEqual(body["message"], INTERNAL_MESSAGE)
        self.assertNotIn("weights.pt", json.dumps(body))

    def test_an_ambiguous_name_returns_its_code_and_the_matching_objects(self):
        services = ClassifyServices()
        services.spectrum.get_spectrum_data.side_effect = AmbiguousDesignationException(
            "2002",
            [
                {"designation": "SN 2002ap", "object_type": "SN Ic", "redshift": 0.002},
                {"designation": "SN 2002bo", "object_type": "", "redshift": None},
            ],
        )
        body = self.assertRefusal(
            self.classify({"modelType": "dash", "objectName": "2002"}, services),
            409,
            "ambiguous_designation",
        )
        self.assertEqual(
            [item["designation"] for item in body["objects"]],
            ["SN 2002ap", "SN 2002bo"],
        )

    def test_a_get_to_classify_is_refused_in_the_shared_shape(self):
        with classification_open():
            response = self.client.get(self.url)
        self.assertRefusal(response, 405, "method_not_allowed")
        self.assertEqual(response["Allow"], "POST")

    def test_an_unknown_api_path_is_refused_in_the_shared_shape(self):
        response = self.client.get("/astrodash/api/v1/no-such-route")
        self.assertRefusal(response, 404, "not_found")

    def test_a_model_upload_is_refused_as_needing_sign_in(self):
        """Covers AE2."""
        response = self.client.post(reverse("astrodash_api:upload_model"))
        body = self.assertRefusal(response, 401, "sign_in_required")
        self.assertEqual(set(body), CONTRACT_MEMBERS)

    def test_a_get_reference_route_that_fails_keeps_its_detail_member(self):
        handler = mock.MagicMock()
        handler.get_template_spectrum.side_effect = TemplateNotFoundException("Zz", "1")
        service = mock.MagicMock(template_handler=handler)
        with mock.patch(
            "astrodash.views.get_template_analysis_service", return_value=service
        ):
            response = self.client.get(
                reverse("astrodash_api:template_spectrum"), {"sn_type": "Zz"}
            )
        self.assertEqual(response.status_code, 404)
        self.assertIn("detail", response.json())


class RecordedParametersTests(TestCase):
    """A refused request records no usage event, and an accepted one only checked values."""

    url = reverse("astrodash_api:process_spectrum")

    def test_a_refused_value_records_no_usage_event(self):
        with recording_on() as writer, classification_open(), ClassifyServices():
            response = self.client.post(
                self.url,
                data={
                    "params": json.dumps({"modelType": "dash", "smoothing": "a lot"})
                },
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(writer.events(), [])


class RedshiftRefusalTests(SimpleTestCase):
    """A redshift that cannot be estimated is a refusal, not a 200 with nulls."""

    def test_a_failed_estimate_is_refused(self):
        service = mock.MagicMock(
            estimate_redshift_from_spectrum=mock.AsyncMock(
                return_value={
                    "estimated_redshift": None,
                    "estimated_redshift_error": None,
                    "message": "Redshift estimation failed: boom",
                }
            )
        )
        with classification_open(), mock.patch(
            "astrodash.views.get_redshift_service", return_value=service
        ):
            response = self.client.post(
                reverse("astrodash_api:estimate_redshift"),
                data={"file": spectrum_upload(), "sn_type": "Ia", "age_bin": "2 to 6"},
            )
        self.assertEqual(response.status_code, 422)
        body = response.json()
        self.assertEqual(body["code"], "redshift_not_estimated")
        self.assertNotIn("boom", body["message"])

    def test_a_missing_field_is_refused_by_name(self):
        with classification_open():
            response = self.client.post(
                reverse("astrodash_api:estimate_redshift"),
                data={"file": spectrum_upload(), "sn_type": "Ia"},
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["param"], "age_bin")
