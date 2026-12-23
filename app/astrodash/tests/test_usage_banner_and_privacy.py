"""Every page offers the usage choice until it is made, and links the notice."""

from typing import Dict
from unittest import mock

from django.test import Client, TestCase
from django.urls import reverse

from astrodash.core.usage import consent
from astrodash.tests.usage_fixtures import recording_on

BANNER = 'id="usage-consent-banner"'


def pages() -> Dict[str, str]:
    return {
        "index": reverse("astrodash:landing_page"),
        "classify": reverse("astrodash:classify"),
        "batch": reverse("astrodash:batch_process_ui"),
        "twins": reverse("astrodash:spectral_twins"),
        "login": reverse("login"),
    }


class BannerAndPrivacyTestCase(TestCase):
    def setUp(self):
        self.enterContext(recording_on())
        session = self.client.session
        session["selected_model_type"] = "dash"
        session.save()
        limiter = mock.patch.object(consent, "_limiter", consent.IssueLimiter())
        limiter.start()
        self.addCleanup(limiter.stop)

    def pages(self):
        return pages()

    def choose(self, action):
        self.client.post(reverse("astrodash:usage_consent"), {"action": action})


class BannerTests(BannerAndPrivacyTestCase):
    def test_unanswered_visitors_see_the_banner_and_the_notice_link_everywhere(self):
        privacy = reverse("astrodash:privacy")
        for name, url in self.pages().items():
            with self.subTest(page=name):
                body = self.client.get(url).content.decode()
                self.assertIn(BANNER, body)
                self.assertIn('value="accept"', body)
                self.assertIn('value="decline"', body)
                self.assertIn(f'href="{privacy}"', body)

    def test_accept_and_decline_controls_carry_equal_weight(self):
        body = self.client.get(reverse("astrodash:landing_page")).content.decode()
        banner = body[body.index(BANNER) :]
        accept = banner[banner.index('value="accept"') :].split(">")[0]
        decline = banner[banner.index('value="decline"') :].split(">")[0]
        self.assertEqual(
            accept.replace("accept", "X").replace(" mr-2", ""),
            decline.replace("decline", "X"),
        )

    def test_banner_is_gone_after_accept_and_after_decline(self):
        for action in ("accept", "decline"):
            with self.subTest(action=action):
                self.client.cookies.clear()
                self.setUp()
                self.choose(action)
                for name, url in self.pages().items():
                    body = self.client.get(url).content.decode()
                    self.assertNotIn(BANNER, body, f"{name} after {action}")

    def test_iframe_twins_page_has_no_banner(self):
        body = self.client.get(reverse("astrodash:dash_twins")).content.decode()
        self.assertNotIn(BANNER, body)

    def test_anonymous_visitor_on_the_twins_page_gets_a_csrf_cookie(self):
        response = Client().get(reverse("astrodash:spectral_twins"))
        self.assertIn("csrftoken", response.cookies)

    def test_footer_links_the_notice_on_every_page_after_a_choice(self):
        self.choose("decline")
        privacy = reverse("astrodash:privacy")
        for name, url in self.pages().items():
            with self.subTest(page=name):
                self.assertIn(
                    f'href="{privacy}"', self.client.get(url).content.decode()
                )


class RecordingOffTests(TestCase):
    """With recording off, as before the chart enables it, nothing is shown."""

    def test_no_page_shows_the_banner_while_recording_is_off(self):
        session = self.client.session
        session["selected_model_type"] = "dash"
        session.save()
        for name, url in pages().items():
            with self.subTest(page=name):
                body = self.client.get(url).content.decode()
                self.assertNotIn(BANNER, body)
                self.assertNotIn(f'href="{reverse("astrodash:privacy")}"', body)

    def test_the_privacy_notice_is_not_served_while_recording_is_off(self):
        response = self.client.get(reverse("astrodash:privacy"))
        self.assertEqual(response.status_code, 404)


class PrivacyPageTests(BannerAndPrivacyTestCase):
    def test_notice_states_what_the_reader_needs(self):
        response = self.client.get(reverse("astrodash:privacy"))
        self.assertEqual(response.status_code, 200)
        body = " ".join(response.content.decode().split())
        for text in (
            "deleted about 90 days after they are recorded",
            "figures compiled from the records",
            "administrators and operators",
            "support@scimma.org",
            consent.CONSENT_COOKIE,
            consent.VISITOR_COOKIE,
            "IP Geolocation by DB-IP",
            "never stored, logged or sent anywhere else",
            "how many spectra you uploaded and how many were matched",
        ):
            with self.subTest(text=text):
                self.assertIn(text, body)

    def test_notice_states_what_happens_to_uploads_and_addresses(self):
        response = self.client.get(reverse("astrodash:privacy"))
        body = " ".join(response.content.decode().split())
        for text in (
            "uses your network address, in hashed form, to count your requests",
            "Your network address is not stored for this or any other purpose",
            "The contents of an uploaded file are never recorded",
            "The values computed from your upload, such as the results shown, "
            "are kept with your session for its two weeks",
            "is not stored once its classification has been returned",
        ):
            with self.subTest(text=text):
                self.assertIn(text, body)

    def test_notice_states_the_configured_retention(self):
        with mock.patch.dict(
            "os.environ", {"ASTRODASH_USAGE_RETENTION_DAYS": "45"}, clear=False
        ):
            response = self.client.get(reverse("astrodash:privacy"))
        body = " ".join(response.content.decode().split())
        self.assertIn("deleted about 45 days after they are recorded", body)

    def test_unanswered_visitor_is_offered_accept_and_decline(self):
        body = self.client.get(reverse("astrodash:privacy")).content.decode()
        form = body[body.index('id="your-choice"') :]
        self.assertIn('value="accept"', form)
        self.assertNotIn('value="withdraw"', form)

    def test_accepted_visitor_is_offered_withdraw_and_shown_their_id(self):
        self.choose("accept")
        signed = self.client.cookies[consent.VISITOR_COOKIE].value
        visitor_id = signed.split(":")[0]
        body = self.client.get(reverse("astrodash:privacy")).content.decode()
        form = body[body.index('id="your-choice"') :]
        self.assertIn('value="withdraw"', form)
        self.assertNotIn('value="accept"', form)
        self.assertIn(visitor_id, form)

    def test_declined_visitor_is_offered_accept_only(self):
        self.choose("decline")
        body = self.client.get(reverse("astrodash:privacy")).content.decode()
        form = body[body.index('id="your-choice"') :]
        self.assertIn('value="accept"', form)
        self.assertNotIn('value="decline"', form)
        self.assertNotIn('value="withdraw"', form)

    def test_withdraw_from_the_notice_returns_to_it(self):
        self.choose("accept")
        response = self.client.post(
            reverse("astrodash:usage_consent"),
            {"action": "withdraw", "next": reverse("astrodash:privacy")},
        )
        self.assertEqual(response["Location"], reverse("astrodash:privacy"))
