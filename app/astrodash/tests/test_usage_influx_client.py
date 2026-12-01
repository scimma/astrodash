"""The InfluxDB writer never raises into its caller and backs off after failure.

A fake session stands in for ``requests`` and a fake clock for time, so these
tests make no network call.
"""

from datetime import datetime, timezone
from unittest import mock

import requests
from django.test import SimpleTestCase

from astrodash.infrastructure.usage import USAGE_LOGGER_NAME
from astrodash.infrastructure.usage.influx_client import InfluxClient

PASSWORD = "pw-never-logged-5e1d"
LINES = [
    "usage,event=a count=1i 1",
    "usage,event=b count=1i 2",
    "usage,event=c count=1i 3",
]


class FakeResponse:
    def __init__(self, status_code, text=""):
        self.status_code = status_code
        self.text = text


class FakeSession:
    """Records each POST and answers from a queue of responses or exceptions."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def make_client(session, clock=None, **overrides):
    options = dict(
        url="https://influx.example.org:8086",
        database="astrodash_usage",
        username="writer",
        password=PASSWORD,
        retention_policy=None,
        cert_pair=None,
        connect_timeout=2.0,
        read_timeout=3.0,
        pause_seconds=60.0,
    )
    options.update(overrides)
    return InfluxClient(session=session, clock=clock or FakeClock(), **options)


class WriteTests(SimpleTestCase):
    def test_204_is_success_with_one_post_carrying_every_line(self):
        session = FakeSession(FakeResponse(204))
        self.assertTrue(make_client(session).write(LINES))
        self.assertEqual(len(session.calls), 1)
        url, kwargs = session.calls[0]
        self.assertEqual(url, "https://influx.example.org:8086/write")
        self.assertEqual(kwargs["data"].decode("utf-8").split("\n"), LINES)
        self.assertEqual(kwargs["params"]["db"], "astrodash_usage")
        self.assertEqual(kwargs["params"]["precision"], "ns")
        self.assertNotIn("rp", kwargs["params"])
        self.assertEqual(kwargs["auth"], ("writer", PASSWORD))
        self.assertEqual(kwargs["timeout"], (2.0, 3.0))
        self.assertIsNone(kwargs.get("cert"))

    def test_retention_policy_is_sent_when_configured(self):
        session = FakeSession(FakeResponse(204))
        make_client(session, retention_policy="twenty_five_months").write(LINES)
        self.assertEqual(session.calls[0][1]["params"]["rp"], "twenty_five_months")

    def test_certificate_pair_is_passed_when_configured(self):
        session = FakeSession(FakeResponse(204))
        make_client(session, cert_pair=("/c.crt", "/c.key")).write(LINES)
        self.assertEqual(session.calls[0][1]["cert"], ("/c.crt", "/c.key"))

    def test_no_lines_makes_no_call(self):
        session = FakeSession()
        self.assertTrue(make_client(session).write([]))
        self.assertEqual(session.calls, [])


class FailureTests(SimpleTestCase):
    def _assert_pausing_failure(self, outcome):
        clock = FakeClock()
        session = FakeSession(outcome)
        client = make_client(session, clock=clock)
        with self.assertLogs(USAGE_LOGGER_NAME, level="WARNING") as logs:
            self.assertFalse(client.write(LINES))
            # Paused: the next write makes no network call.
            self.assertFalse(client.write(LINES))
        self.assertEqual(len(session.calls), 1)
        self.assertIn("3 usage events", logs.output[0])
        self.assertIn("paused", logs.output[1])
        for line in logs.output:
            self.assertNotIn(PASSWORD, line)
        return clock, session, client

    def test_401_fails_and_pauses(self):
        self._assert_pausing_failure(FakeResponse(401, f"bad password {PASSWORD}"))

    def test_500_fails_and_pauses(self):
        self._assert_pausing_failure(FakeResponse(500))

    def test_connection_error_fails_without_raising(self):
        self._assert_pausing_failure(requests.ConnectionError(f"refused {PASSWORD}"))

    def test_timeout_fails_without_raising(self):
        self._assert_pausing_failure(requests.Timeout("read timed out"))

    def test_write_resumes_after_the_pause_elapses(self):
        clock, session, client = self._assert_pausing_failure(FakeResponse(503))
        session.outcomes.append(FakeResponse(204))
        clock.now += 60.0
        self.assertTrue(client.write(LINES))
        self.assertEqual(len(session.calls), 2)

    def test_400_fails_logs_the_count_and_does_not_pause(self):
        session = FakeSession(FakeResponse(400, "partial write"), FakeResponse(204))
        client = make_client(session)
        with self.assertLogs(USAGE_LOGGER_NAME, level="WARNING") as logs:
            self.assertFalse(client.write(LINES))
        self.assertIn("rejected 3 usage events", logs.output[0])
        self.assertTrue(client.write(LINES))
        self.assertEqual(len(session.calls), 2)


class FakeQueryResponse:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self.payload = payload

    def json(self):
        if self.payload is None:
            raise ValueError("not json")
        return self.payload


class FakeQuerySession:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def series(rows):
    return {
        "results": [
            {
                "statement_id": 0,
                "series": [
                    {
                        "name": "astrodash_usage",
                        "columns": ["time", "event", "visitor"],
                        "values": rows,
                    }
                ],
            }
        ]
    }


class QueryTests(SimpleTestCase):
    START = datetime(2026, 1, 1, tzinfo=timezone.utc)
    END = datetime(2027, 1, 1, tzinfo=timezone.utc)

    def test_rows_come_back_as_mappings_with_one_query(self):
        session = FakeQuerySession(
            FakeQueryResponse(200, series([[1, "classification", None]]))
        )
        client = make_client(session, retention_policy="twentyfive")
        rows = client.query_events("prod", self.START, self.END)
        self.assertEqual(
            rows, [{"time": 1, "event": "classification", "visitor": None}]
        )
        url, kwargs = session.calls[0]
        self.assertEqual(url, "https://influx.example.org:8086/query")
        statement = kwargs["params"]["q"]
        self.assertIn('FROM "twentyfive"."astrodash_usage"', statement)
        self.assertIn("\"environment\" = 'prod'", statement)
        self.assertIn("time >= '2026-01-01T00:00:00Z'", statement)
        self.assertIn("time < '2027-01-01T00:00:00Z'", statement)
        self.assertEqual(kwargs["params"]["epoch"], "ns")
        self.assertEqual(kwargs["auth"], ("writer", PASSWORD))

    def test_a_full_page_reads_the_next_one(self):
        from astrodash.infrastructure.usage import influx_client

        full = [[i, "classification", None] for i in range(3)]
        session = FakeQuerySession(
            FakeQueryResponse(200, series(full)),
            FakeQueryResponse(200, series([[9, "twins_search", None]])),
        )
        with mock.patch.object(influx_client, "QUERY_PAGE_ROWS", 3):
            rows = make_client(session).query_events("prod", self.START, self.END)
        self.assertEqual(len(rows), 4)
        self.assertIn("OFFSET 3", session.calls[1][1]["params"]["q"])

    def test_an_empty_period_returns_no_rows(self):
        session = FakeQuerySession(
            FakeQueryResponse(200, {"results": [{"statement_id": 0}]})
        )
        self.assertEqual(
            make_client(session).query_events("prod", self.START, self.END), []
        )

    def test_the_environment_is_quoted_safely(self):
        session = FakeQuerySession(FakeQueryResponse(200, {"results": [{}]}))
        make_client(session).query_events("pr'od", self.START, self.END)
        self.assertIn("'pr\\'od'", session.calls[0][1]["params"]["q"])

    def test_failures_raise_without_the_password(self):
        from astrodash.infrastructure.usage.influx_client import InfluxQueryError

        for outcome in (
            FakeQueryResponse(401),
            FakeQueryResponse(200, {"results": [{"error": f"auth {PASSWORD}"}]}),
            FakeQueryResponse(200, None),
            requests.ConnectionError(f"refused {PASSWORD}"),
        ):
            with self.subTest(outcome=outcome):
                with self.assertRaises(InfluxQueryError) as raised:
                    make_client(FakeQuerySession(outcome)).query_events(
                        "prod", self.START, self.END
                    )
                self.assertNotIn(PASSWORD, str(raised.exception))


def policies(*rows):
    return {
        "results": [
            {
                "statement_id": 0,
                "series": [
                    {
                        "columns": [
                            "name",
                            "duration",
                            "shardGroupDuration",
                            "replicaN",
                            "default",
                        ],
                        "values": [list(row) for row in rows],
                    }
                ],
            }
        ]
    }


class RetentionPolicyTests(SimpleTestCase):
    def test_durations_are_read_as_seconds(self):
        from astrodash.infrastructure.usage.influx_client import (
            parse_duration_seconds,
        )

        for text, seconds in (
            ("2160h0m0s", 90 * 86400),
            ("18264h0m0s", 761 * 86400),
            ("0s", 0),
            ("1h30m15s", 5415),
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_duration_seconds(text), seconds)
        for text in ("", "90d", "2160h0m0s junk", "1.5h"):
            with self.subTest(text=text):
                self.assertIsNone(parse_duration_seconds(text))

    def test_policies_are_listed_for_the_quoted_database(self):
        from astrodash.infrastructure.usage.influx_client import RetentionPolicy

        session = FakeQuerySession(
            FakeQueryResponse(
                200,
                policies(
                    ("autogen", "2160h0m0s", "168h0m0s", 1, False),
                    ("ninety_days", "2160h0m0s", "24h0m0s", 1, True),
                ),
            )
        )
        found = make_client(session, database='astro"dash').retention_policies()
        self.assertEqual(
            found,
            [
                RetentionPolicy("autogen", 90 * 86400, False),
                RetentionPolicy("ninety_days", 90 * 86400, True),
            ],
        )
        self.assertEqual(
            session.calls[0][1]["params"]["q"],
            'SHOW RETENTION POLICIES ON "astro\\"dash"',
        )
