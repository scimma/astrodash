"""API classification never takes the worker the web UI and the probes need."""

import json
import os
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase
from django.urls import reverse

from astrodash.api import guard
from astrodash.tests.api_fixtures import ClassifyServices, classification_open
from astrodash.twins_upload_limits import site_slot_keys

CLASSIFY = reverse("astrodash_api:process_spectrum")


def classify(client, address: str = "203.0.113.7"):
    return client.post(
        CLASSIFY,
        data={"params": json.dumps({"modelType": "dash"})},
        REMOTE_ADDR=address,
    )


def caps(api: int = 1, site: int = 2):
    return mock.patch.dict(
        os.environ,
        {
            "ASTRODASH_API_MAX_CONCURRENT": str(api),
            "ASTRODASH_TWINS_UPLOAD_MAX_CONCURRENT": str(site),
        },
    )


class ConcurrencyTests(SimpleTestCase):
    def test_a_second_classification_is_refused_as_busy_while_one_runs(self):
        with classification_open(), caps(api=1), ClassifyServices() as services:
            cache.add(f"{guard.API_SLOT_KEY_PREFIX}0", 1, 60)
            response = classify(self.client)
        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["code"], "busy")
        self.assertEqual(response["Retry-After"], str(body["retry_after_seconds"]))
        services.classification.classify_spectrum.assert_not_called()

    def test_with_every_site_wide_slot_held_by_twins_uploads_api_is_refused(self):
        with classification_open(), caps(api=1, site=2), ClassifyServices() as services:
            for key in site_slot_keys():
                cache.add(key, 1, 60)
            response = classify(self.client)
            # The API slot it took is given back.
            self.assertIsNone(cache.get(f"{guard.API_SLOT_KEY_PREFIX}0"))
        self.assertEqual(response.json()["code"], "busy")
        services.classification.classify_spectrum.assert_not_called()

    def test_a_view_that_raises_still_releases_both_leases(self):
        with classification_open(), caps(), ClassifyServices() as services:
            services.classification.classify_spectrum.side_effect = RuntimeError("boom")
            self.assertEqual(classify(self.client).status_code, 500)
            held = [
                key
                for key in [f"{guard.API_SLOT_KEY_PREFIX}0", *site_slot_keys()]
                if cache.get(key) is not None
            ]
        self.assertEqual(held, [])

    def test_a_lease_never_released_expires_and_the_next_request_runs(self):
        with classification_open(), caps(), mock.patch.dict(
            os.environ, {"ASTRODASH_API_SLOT_LEASE_SECONDS": "1"}
        ), ClassifyServices():
            leases = guard.SlotLeases()
            self.assertIsNone(leases.acquire())  # taken and never released
            self.assertEqual(classify(self.client).status_code, 503)
            with mock.patch(
                "django.core.cache.backends.locmem.time.time",
                return_value=__import__("time").time() + 5,
            ):
                self.assertEqual(classify(self.client).status_code, 200)
