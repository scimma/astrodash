"""Only a verified accept puts identity on a visitor's events.

Addresses come from the ranges reserved for documentation, never from a real
visitor.
"""

import json
import os
from types import SimpleNamespace
from unittest import mock

from django.core import signing
from django.test import Client
from django.urls import reverse

from astrodash.core.usage import consent, events
from astrodash.infrastructure.usage import USAGE_LOGGER_NAME
from astrodash.infrastructure.usage.network_lookup import NetworkInfo
from astrodash.tests.gate_fixtures import classify_post
from astrodash.tests.test_usage_classification_events import (
    ClassifyEventTestCase,
    by_name_spectrum,
    classify_services,
    rest_services,
    spectrum_file,
    upload_spectrum,
)
from astrodash.tests.usage_fixtures import recording_on

VISITOR_ADDRESS = "203.0.113.45"
PROXY_SAW = {"HTTP_X_FORWARDED_FOR": VISITOR_ADDRESS, "REMOTE_ADDR": "10.42.0.9"}


class FakeLookup:
    def __init__(self):
        self.addresses = []

    def lookup(self, address):
        self.addresses.append(address)
        return NetworkInfo("US", "Example University")


class ConsentTestCase(ClassifyEventTestCase):
    def setUp(self):
        super().setUp()
        self.lookup = FakeLookup()
        patcher = mock.patch.object(events, "network_lookup", lambda: self.lookup)
        patcher.start()
        self.addCleanup(patcher.stop)
        limiter = mock.patch.object(consent, "_limiter", consent.IssueLimiter())
        limiter.start()
        self.addCleanup(limiter.stop)

    def choose(self, action, client=None, **extra):
        return (client or self.client).post(
            reverse("astrodash:usage_consent"),
            {"action": action, "next": "/astrodash/classify/"},
            **extra,
        )

    def classify(self):
        return self.post_classify(by_name_spectrum(), classify_post("dash"))

    def post_classify(self, spectrum, data, **files):
        # Every classify in these tests arrives through the ingress proxy.
        patches = classify_services(spectrum)
        for patcher in patches:
            patcher.start()
        try:
            payload = dict(data)
            payload.update(files)
            return self.client.post(
                reverse("astrodash:classify"), data=payload, **PROXY_SAW
            )
        finally:
            for patcher in patches:
                patcher.stop()


class ConsentFlowTests(ConsentTestCase):
    def test_no_answer_records_no_identity_and_makes_no_lookup(self):
        with recording_on() as writer:
            response = self.classify()
        [(tags, fields)] = writer.events()
        self.assertEqual(tags["identified"], "no")
        self.assertNotIn("visitor", tags)
        self.assertNotIn("country", fields)
        self.assertNotIn("network_owner", fields)
        self.assertNotIn(consent.VISITOR_COOKIE, response.cookies)
        self.assertEqual(self.lookup.addresses, [])

    def test_accept_sets_both_cookies_and_redirects(self):
        response = self.choose("accept")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/astrodash/classify/")
        visitor = response.cookies[consent.VISITOR_COOKIE]
        self.assertTrue(visitor["httponly"])
        self.assertTrue(visitor["secure"])
        self.assertEqual(visitor["samesite"], "Lax")
        self.assertEqual(visitor["max-age"], 395 * 24 * 3600)
        choice = response.cookies[consent.CONSENT_COOKIE]
        self.assertEqual(choice.value, consent.ACCEPTED)
        self.assertEqual(choice["max-age"], 395 * 24 * 3600)

    def test_accepted_visitor_events_carry_identity_but_never_the_address(self):
        self.choose("accept")
        cookies = {name: morsel.value for name, morsel in self.client.cookies.items()}
        visitor_id = consent.verified_visitor_id(SimpleNamespace(COOKIES=cookies))
        with recording_on() as writer, self.assertLogs(
            USAGE_LOGGER_NAME, level="DEBUG"
        ) as logs:
            events.logger.debug("capture marker")
            upload = dict(classify_post("dash"), supernova_name="")
            self.post_classify(upload_spectrum(), upload, file=spectrum_file())
        [(tags, fields)] = writer.events()
        self.assertEqual(tags["identified"], "yes")
        self.assertEqual(tags["visitor"], visitor_id)
        self.assertEqual(fields["country"], "US")
        self.assertEqual(fields["network_owner"], "Example University")
        self.assertEqual(self.lookup.addresses, [VISITOR_ADDRESS])
        for line in writer.lines + logs.output:
            self.assertNotIn(VISITOR_ADDRESS, line)
            self.assertNotIn("10.42.0.9", line)

    def test_events_before_accept_stay_anonymous(self):
        with recording_on() as writer:
            self.classify()
            self.choose("accept")
            self.classify()
        first, second = writer.events()
        self.assertEqual(first[0]["identified"], "no")
        self.assertNotIn("visitor", first[0])
        self.assertEqual(second[0]["identified"], "yes")
        self.assertIn("visitor", second[0])

    def test_withdraw_removes_the_id_and_later_events_are_anonymous(self):
        self.choose("accept")
        response = self.choose("withdraw")
        self.assertEqual(response.cookies[consent.VISITOR_COOKIE].value, "")
        self.assertEqual(response.cookies[consent.VISITOR_COOKIE]["max-age"], 0)
        self.assertEqual(
            response.cookies[consent.CONSENT_COOKIE].value, consent.DECLINED
        )
        with recording_on() as writer:
            self.classify()
        [(tags, _)] = writer.events()
        self.assertEqual(tags["identified"], "no")

    def test_decline_never_sets_a_visitor_cookie(self):
        response = self.choose("decline")
        self.assertNotIn(
            consent.VISITOR_COOKIE, {k for k, v in response.cookies.items() if v.value}
        )
        self.assertEqual(
            response.cookies[consent.CONSENT_COOKIE].value, consent.DECLINED
        )
        later = self.classify()
        self.assertNotIn(consent.VISITOR_COOKIE, later.cookies)

    def test_tampered_visitor_cookie_counts_as_no_consent(self):
        self.choose("accept")
        self.client.cookies[consent.VISITOR_COOKIE] = "forged-visitor-id:abc"
        with recording_on() as writer:
            self.classify()
        [(tags, _)] = writer.events()
        self.assertEqual(tags["identified"], "no")
        for line in writer.lines:
            self.assertNotIn("forged-visitor-id", line)

    def test_cookie_signed_with_another_key_counts_as_no_consent(self):
        self.choose("accept")
        forged = signing.Signer(
            key="another-secret-key-" + "x" * 40, salt=consent.VISITOR_SALT
        ).sign("feedbeef" * 4)
        self.client.cookies[consent.VISITOR_COOKIE] = forged
        with recording_on() as writer:
            self.classify()
        [(tags, _)] = writer.events()
        self.assertEqual(tags["identified"], "no")

    def test_accepting_twice_keeps_the_same_id(self):
        first = self.choose("accept").cookies[consent.VISITOR_COOKIE].value
        second = self.choose("accept")
        self.assertNotIn(consent.VISITOR_COOKIE, second.cookies)
        self.assertEqual(self.client.cookies[consent.VISITOR_COOKIE].value, first)

    def test_script_submission_gets_204_with_cookies(self):
        response = self.choose("accept", HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(response.status_code, 204)
        self.assertIn(consent.VISITOR_COOKIE, response.cookies)
        self.assertIn(consent.CONSENT_COOKIE, response.cookies)
        self.assertNotIn("Location", response)

    def test_return_path_on_another_host_goes_to_the_index(self):
        for target in (
            "https://evil.example/",
            "//evil.example/x",
            "javascript:alert(1)",
        ):
            with self.subTest(target=target):
                response = self.client.post(
                    reverse("astrodash:usage_consent"),
                    {"action": "decline", "next": target},
                )
                self.assertEqual(
                    response["Location"], reverse("astrodash:landing_page")
                )

    def test_unknown_action_is_refused(self):
        response = self.client.post(
            reverse("astrodash:usage_consent"), {"action": "maybe"}
        )
        self.assertEqual(response.status_code, 400)

    def test_consent_post_without_csrf_token_is_refused(self):
        response = self.choose("accept", client=Client(enforce_csrf_checks=True))
        self.assertEqual(response.status_code, 403)

    def test_selection_report_from_consenting_visitor_is_identified(self):
        self.choose("accept")
        with recording_on() as writer:
            self.client.post(
                reverse("astrodash:twins_selection"),
                {"dataset": "rest_frame", "object": "SN 2011fe"},
                **PROXY_SAW,
            )
        [(tags, fields)] = writer.events()
        self.assertEqual(tags["identified"], "yes")
        self.assertEqual(fields["country"], "US")


class ApiIdentityTests(ConsentTestCase):
    def rest_process(self):
        patches = rest_services(by_name_spectrum())
        for patcher in patches:
            patcher.start()
        try:
            return self.client.post(
                reverse("astrodash_api:process_spectrum"),
                {"params": json.dumps({"modelType": "dash", "objectName": "SN2011fe"})},
                **PROXY_SAW,
            )
        finally:
            for patcher in patches:
                patcher.stop()

    def test_api_request_without_cookies_is_anonymous(self):
        with recording_on() as writer:
            self.rest_process()
        [(tags, _)] = writer.events()
        self.assertEqual(tags["identified"], "no")
        self.assertEqual(self.lookup.addresses, [])

    def test_api_request_with_a_valid_visitor_cookie_is_still_anonymous(self):
        self.choose("accept")
        with recording_on() as writer:
            self.rest_process()
        [(tags, _)] = writer.events()
        self.assertEqual(tags["identified"], "no")
        self.assertNotIn("visitor", tags)
        self.assertEqual(self.lookup.addresses, [])


class IssueCapTests(ConsentTestCase):
    def test_accept_over_the_cap_sets_no_cookie_and_leaves_the_choice_open(self):
        clock = [1000.0]
        limiter = consent.IssueLimiter(clock=lambda: clock[0])
        with mock.patch.object(consent, "_limiter", limiter), mock.patch.dict(
            os.environ, {"ASTRODASH_USAGE_VISITOR_ID_CAP_PER_HOUR": "2"}
        ):
            for _ in range(2):
                self.assertIn(
                    consent.VISITOR_COOKIE,
                    self.choose("accept", client=Client()).cookies,
                )
            with self.assertLogs(USAGE_LOGGER_NAME, level="WARNING"):
                third = self.choose("accept", client=Client())
            self.assertNotIn(consent.VISITOR_COOKIE, third.cookies)
            self.assertNotIn(consent.CONSENT_COOKIE, third.cookies)

            clock[0] += 3600
            fourth = self.choose("accept", client=Client())
            self.assertIn(consent.VISITOR_COOKIE, fourth.cookies)


class ScriptOverCapTests(ConsentTestCase):
    def test_script_accept_over_the_cap_is_refused_without_cookies(self):
        limiter = consent.IssueLimiter()
        with mock.patch.object(consent, "_limiter", limiter), mock.patch.dict(
            os.environ, {"ASTRODASH_USAGE_VISITOR_ID_CAP_PER_HOUR": "0"}
        ):
            response = self.choose("accept", HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(response.status_code, 429)
        self.assertNotIn(consent.VISITOR_COOKIE, response.cookies)
        self.assertNotIn(consent.CONSENT_COOKIE, response.cookies)
