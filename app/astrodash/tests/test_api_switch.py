"""One switch opens API classification and redshift, and nothing else opens with it."""

import json
import os
from unittest import mock

from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from astrodash.tests.api_fixtures import REAL_SECRET_KEY, ClassifyServices, fresh_caches

SWITCH_ON = {"ASTRODASH_API_CLASSIFICATION_ENABLED": "true"}
COMMITTED_KEY = "django-insecure-the-committed-placeholder"
CLASSIFY = reverse("astrodash_api:process_spectrum")
REDSHIFT = reverse("astrodash_api:estimate_redshift")
MODEL_ID = "00000000-0000-0000-0000-000000000001"


def classify(client):
    return client.post(CLASSIFY, data={"params": json.dumps({"modelType": "dash"})})


@override_settings(CACHES=fresh_caches())
class SwitchTests(SimpleTestCase):
    def test_switched_off_classify_and_redshift_refuse_without_running(self):
        with mock.patch.dict(os.environ, {}, clear=False), override_settings(
            SECRET_KEY=REAL_SECRET_KEY
        ), ClassifyServices() as services:
            os.environ.pop("ASTRODASH_API_CLASSIFICATION_ENABLED", None)
            for response in (classify(self.client), self.client.post(REDSHIFT)):
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json()["code"], "not_available")
        services.classification.classify_spectrum.assert_not_called()
        services.spectrum.get_spectrum_data.assert_not_called()

    def test_switched_on_with_a_real_key_classify_reaches_the_service(self):
        with mock.patch.dict(os.environ, SWITCH_ON), override_settings(
            SECRET_KEY=REAL_SECRET_KEY
        ), ClassifyServices() as services:
            response = classify(self.client)
        self.assertEqual(response.status_code, 200)
        services.classification.classify_spectrum.assert_called_once()

    def test_switched_on_with_the_committed_key_classify_still_refuses(self):
        with mock.patch.dict(os.environ, SWITCH_ON), override_settings(
            SECRET_KEY=COMMITTED_KEY
        ), ClassifyServices() as services:
            response = classify(self.client)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["code"], "not_available")
        services.classification.classify_spectrum.assert_not_called()

    def test_the_old_writes_variable_opens_nothing(self):
        with mock.patch.dict(
            os.environ, {"ASTRODASH_API_WRITES_ENABLED": "true"}
        ), override_settings(SECRET_KEY=REAL_SECRET_KEY), ClassifyServices():
            os.environ.pop("ASTRODASH_API_CLASSIFICATION_ENABLED", None)
            response = classify(self.client)
        self.assertEqual(response.status_code, 403)


@override_settings(CACHES=fresh_caches())
class ClosedRouteTests(SimpleTestCase):
    def requests(self):
        return [
            self.client.post(reverse("astrodash_api:upload_model")),
            self.client.put(reverse("astrodash_api:update_model", args=[MODEL_ID])),
            self.client.delete(reverse("astrodash_api:delete_model", args=[MODEL_ID])),
        ]

    def test_model_management_needs_sign_in_whether_the_switch_is_on_or_off(self):
        for env in ({}, SWITCH_ON):
            with mock.patch.dict(os.environ, env), override_settings(
                SECRET_KEY=REAL_SECRET_KEY
            ):
                for response in self.requests():
                    self.assertEqual(response.status_code, 401)
                    self.assertEqual(response.json()["code"], "sign_in_required")

    def test_batch_is_not_available_whether_the_switch_is_on_or_off(self):
        for env in ({}, SWITCH_ON):
            with mock.patch.dict(os.environ, env), override_settings(
                SECRET_KEY=REAL_SECRET_KEY
            ):
                response = self.client.post(reverse("astrodash_api:batch_process"))
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json()["code"], "not_available")
