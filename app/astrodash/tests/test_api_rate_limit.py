"""One caller cannot spend more than its allowance, and its address is never kept."""

import json
import os
from unittest import mock

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from django.urls import reverse

from astrodash.api import guard
from astrodash.tests.api_fixtures import ClassifyServices, classification_open

CLASSIFY = reverse("astrodash_api:process_spectrum")
REDSHIFT = reverse("astrodash_api:estimate_redshift")
ADDRESS = "203.0.113.7"
OTHER_ADDRESS = "198.51.100.9"
LIMIT = 3
# The start of a minute, so a test knows how much of the window is left.
MINUTE_START = 1_800_000_000 - (1_800_000_000 % 60)


def limit(n: int = LIMIT):
    return mock.patch.dict(os.environ, {"ASTRODASH_API_RATE_LIMIT_PER_MINUTE": str(n)})


def at(seconds: float):
    """Freeze the limiter's clock."""
    return mock.patch("astrodash.api.guard.time.time", return_value=seconds)


class RateLimitTests(SimpleTestCase):
    def classify(self, address: str = ADDRESS, **data):
        data.setdefault("params", json.dumps({"modelType": "dash"}))
        return self.client.post(CLASSIFY, data=data, REMOTE_ADDR=address)

    def test_a_caller_at_its_limit_is_refused_with_a_retry_time(self):
        """Covers AE1."""
        with classification_open(), limit(), at(
            MINUTE_START + 20
        ), ClassifyServices() as s:
            for _ in range(LIMIT):
                self.assertEqual(self.classify().status_code, 200)
            refused = self.classify()
        self.assertEqual(refused.status_code, 429)
        body = refused.json()
        self.assertEqual(body["code"], "rate_limited")
        self.assertIs(body["retryable"], True)
        self.assertEqual(body["retry_after_seconds"], 40)
        self.assertEqual(refused["Retry-After"], "40")
        self.assertEqual(s.classification.classify_spectrum.call_count, LIMIT)

    def test_the_next_minute_accepts_again_and_the_old_counter_is_gone(self):
        with classification_open(), limit(), ClassifyServices():
            with at(MINUTE_START + 59):
                for _ in range(LIMIT):
                    self.classify()
                old_key = guard.RateWindow(self.request_for(ADDRESS)).key
                self.assertEqual(self.classify().status_code, 429)
            with at(MINUTE_START + 60):
                self.assertEqual(self.classify().status_code, 200)
            with at(MINUTE_START + 61):
                # The counter's timeout outlives its minute by a second at most.
                self.assertIsNone(cache.get(old_key))

    def request_for(self, address: str):
        from django.test import RequestFactory

        return RequestFactory().post(CLASSIFY, REMOTE_ADDR=address)

    def test_two_callers_have_separate_allowances(self):
        with classification_open(), limit(1), at(MINUTE_START), ClassifyServices():
            self.assertEqual(self.classify(ADDRESS).status_code, 200)
            self.assertEqual(self.classify(OTHER_ADDRESS).status_code, 200)
            self.assertEqual(self.classify(ADDRESS).status_code, 429)

    def test_two_ipv6_addresses_in_one_slash_64_share_an_allowance(self):
        with classification_open(), limit(1), at(MINUTE_START), ClassifyServices():
            self.assertEqual(self.classify("2001:db8:1:2::1").status_code, 200)
            self.assertEqual(self.classify("2001:db8:1:2:ffff::9").status_code, 429)
            self.assertEqual(self.classify("2001:db8:1:3::1").status_code, 200)

    def test_classify_and_redshift_draw_on_one_allowance(self):
        upload = SimpleUploadedFile("sn.dat", b"4000 1.0\n4001 1.0\n")
        with classification_open(), limit(1), at(MINUTE_START), ClassifyServices():
            self.assertEqual(self.classify().status_code, 200)
            redshift = self.client.post(
                REDSHIFT,
                data={"file": upload, "sn_type": "Ia", "age_bin": "2 to 6"},
                REMOTE_ADDR=ADDRESS,
            )
        self.assertEqual(redshift.status_code, 429)

    def test_a_refused_request_spends_none_of_the_allowance(self):
        with classification_open(), limit(1), at(MINUTE_START), ClassifyServices():
            with mock.patch.dict(os.environ, {"ASTRODASH_API_UPLOAD_MAX_BYTES": "10"}):
                self.assertEqual(self.classify().status_code, 413)
            with mock.patch(
                "astrodash.api.guard.SlotLeases.acquire",
                return_value=guard._busy(),
            ):
                self.assertEqual(self.classify().status_code, 503)
            self.assertEqual(self.classify().status_code, 200)
            self.assertEqual(self.classify().status_code, 429)
            self.assertEqual(self.classify().status_code, 429)

    def test_no_cache_key_and_no_log_line_holds_the_address(self):
        with classification_open(), limit(1), at(MINUTE_START), ClassifyServices():
            with self.assertLogs(level="DEBUG") as logs:
                self.classify()
                self.classify()
                guard.logger.debug("probe")
            keys = list(cache._cache.keys())
        self.assertTrue(keys)
        self.assertFalse([key for key in keys if ADDRESS in key])
        self.assertFalse([line for line in logs.output if ADDRESS in line])

    def test_a_store_that_raises_refuses_without_classifying(self):
        with classification_open(), ClassifyServices() as services, mock.patch(
            "astrodash.api.guard.cache.get", side_effect=ConnectionError("down")
        ):
            response = self.classify()
        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["code"], "service_unavailable")
        self.assertEqual(response["Retry-After"], str(body["retry_after_seconds"]))
        services.classification.classify_spectrum.assert_not_called()
