"""Startup compares the configured retention days with InfluxDB's policy."""

import logging

from django.test import SimpleTestCase

from astrodash.core.usage.retention import check_retention
from astrodash.infrastructure.usage.influx_client import (
    InfluxQueryError,
    RetentionPolicy,
)

DAY = 86400


class FakeReader:
    def __init__(self, policies=(), error=None):
        self.policies = list(policies)
        self.error = error

    def retention_policies(self):
        if self.error:
            raise self.error
        return self.policies


NINETY_DEFAULT = [
    RetentionPolicy("autogen", 30 * DAY, False),
    RetentionPolicy("ninety_days", 90 * DAY, True),
]


class CheckRetentionTests(SimpleTestCase):
    def test_matching_default_policy_is_info(self):
        level, line = check_retention(FakeReader(NINETY_DEFAULT), None, 90)
        self.assertEqual(level, logging.INFO)
        self.assertIn("policy ninety_days keeps events 90 days", line)

    def test_named_policy_is_the_one_compared(self):
        level, line = check_retention(FakeReader(NINETY_DEFAULT), "autogen", 90)
        self.assertEqual(level, logging.WARNING)
        self.assertIn("policy autogen keeps events 30 days", line)
        self.assertIn("ASTRODASH_USAGE_RETENTION_DAYS is 90", line)

    def test_a_different_period_warns(self):
        level, line = check_retention(FakeReader(NINETY_DEFAULT), None, 761)
        self.assertEqual(level, logging.WARNING)
        self.assertIn("mismatch", line)

    def test_a_policy_keeping_events_forever_warns(self):
        reader = FakeReader([RetentionPolicy("autogen", 0, True)])
        level, line = check_retention(reader, None, 90)
        self.assertEqual(level, logging.WARNING)
        self.assertIn("forever", line)

    def test_a_missing_policy_warns(self):
        for configured, expected in (("gone", "policy gone"), (None, "default")):
            with self.subTest(configured=configured):
                reader = FakeReader([RetentionPolicy("other", 90 * DAY, False)])
                level, line = check_retention(reader, configured, 90)
                self.assertEqual(level, logging.WARNING)
                self.assertIn(expected, line)

    def test_an_unreadable_duration_warns(self):
        reader = FakeReader([RetentionPolicy("odd", None, True)])
        level, line = check_retention(reader, None, 90)
        self.assertEqual(level, logging.WARNING)
        self.assertIn("could not be read", line)

    def test_a_failed_read_warns_with_only_the_kind_of_failure(self):
        reader = FakeReader(error=InfluxQueryError("InfluxDB answered HTTP 401"))
        level, line = check_retention(reader, None, 90)
        self.assertEqual(level, logging.WARNING)
        self.assertEqual(
            line, "Usage retention could not be checked: InfluxDB answered HTTP 401"
        )
