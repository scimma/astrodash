"""The usage report turns event rows into the funding-report figures."""

import io
from datetime import datetime, timedelta, timezone
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase

from astrodash.core.usage.report import compute_figures
from astrodash.infrastructure.usage.influx_client import InfluxQueryError
from astrodash.management.commands import usage_report as command_module

PROD = "prod"


def cls(
    visitor=None,
    model="dash",
    source="by_name",
    designation="SN 2011fe",
    env=PROD,
    owner="Example University",
    country="US",
    **extra,
):
    row = {
        "environment": env,
        "event": "classification",
        "surface": "ui",
        "identified": "yes" if visitor else "no",
        "model_id": model,
        "source": source,
        "designation": designation if source == "by_name" else None,
        "object_name": designation if source == "by_name" else None,
    }
    if visitor:
        row.update(visitor=visitor, country=country, network_owner=owner)
    row.update(extra)
    return row


def sel(obj, visitor=None, owner="Example University", country="US", env=PROD):
    row = {
        "environment": env,
        "event": "twins_selection",
        "surface": "ui",
        "identified": "yes" if visitor else "no",
        "dataset": "rest_frame",
        "designation": obj,
    }
    if visitor:
        row.update(visitor=visitor, country=country, network_owner=owner)
    return row


def upload(spectra, visitor=None, owner="Example University", country="US"):
    row = {
        "environment": PROD,
        "event": "twins_upload",
        "surface": "ui",
        "identified": "yes" if visitor else "no",
        "dataset": "observer_frame",
        "spectra": spectra,
        "matched": spectra,
    }
    if visitor:
        row.update(visitor=visitor, country=country, network_owner=owner)
    return row


def search(designation=None, visitor=None, owner="Example University", country="US"):
    row = {
        "environment": PROD,
        "event": "twins_search",
        "surface": "ui",
        "identified": "yes" if visitor else "no",
    }
    if designation:
        row["designation"] = designation
    else:
        row["uploaded"] = True
    if visitor:
        row.update(visitor=visitor, country=country, network_owner=owner)
    return row


class FigureTests(SimpleTestCase):
    def test_only_the_requested_environment_is_counted(self):
        figures = compute_figures([cls(env="dev"), cls(env=PROD)], PROD)
        self.assertEqual(figures.classifications, 1)

    def test_selections_count_unique_objects_and_twins_users(self):
        rows = [sel("SN 2011fe", "v1")] * 3 + [
            sel("SN 1998bw", "v1"),
            sel("SN 1987A", "v1"),
        ]
        figures = compute_figures(rows, PROD)
        self.assertEqual(figures.unique_supernovae_explored, 3)
        self.assertEqual(figures.twins_researchers, 1)

    def test_one_object_across_visitors_and_a_search_counts_once(self):
        rows = [
            sel("SN 2011fe", "v1"),
            sel("SN2011fe", "v2"),
            search("SN 2011fe", "v3"),
        ]
        self.assertEqual(compute_figures(rows, PROD).unique_supernovae_explored, 1)

    def test_upload_search_makes_a_twins_user_but_no_supernova(self):
        figures = compute_figures([search(visitor="v1")], PROD)
        self.assertEqual(figures.twins_researchers, 1)
        self.assertEqual(figures.unique_supernovae_explored, 0)

    def test_explorer_uploads_make_a_twins_user_and_count_searches(self):
        rows = [upload(3, "v1"), upload(2), sel("SN 1998bw", "v2")]
        figures = compute_figures(rows, PROD)
        self.assertEqual(figures.twins_researchers, 2)
        self.assertEqual(figures.unique_supernovae_explored, 1)
        self.assertEqual(figures.upload_searches, 2)
        self.assertEqual(figures.upload_spectra, 5)

    def test_one_designation_classified_five_times(self):
        figures = compute_figures([cls()] * 5, PROD)
        self.assertEqual(figures.by_name_supernovae, 1)
        self.assertEqual(figures.classifications, 5)

    def test_spellings_resolved_to_one_designation_count_once(self):
        rows = [
            cls(object_name=name, designation="SN 2011fe")
            for name in ("sn2011fe", "SN 2011fe", "2011fe", "PTF11kly")
        ]
        self.assertEqual(compute_figures(rows, PROD).by_name_supernovae, 1)

    def test_uploads_are_counted_per_classification(self):
        rows = [cls(source="upload")] * 4 + [cls()]
        figures = compute_figures(rows, PROD)
        self.assertEqual(figures.uploaded_spectra, 4)
        self.assertEqual(figures.by_name_supernovae, 1)

    def test_model_shares_sum_to_100_including_a_gated_model(self):
        rows = (
            [cls(model="dash")] * 2 + [cls(model="1dCNN_noz")] + [cls(model="gated_x")]
        )
        shares = compute_figures(rows, PROD).model_shares
        self.assertEqual(shares, {"dash": 50.0, "1dCNN_noz": 25.0, "gated_x": 25.0})
        self.assertAlmostEqual(sum(shares.values()), 100.0)

    def test_identity_share_is_identified_over_all_events(self):
        rows = [cls("v1"), cls(), cls(), sel("SN 2011fe", "v1")]
        self.assertEqual(compute_figures(rows, PROD).identified_share, 50.0)

    def test_no_identified_events_gives_zeroes_without_error(self):
        figures = compute_figures([cls(), cls()], PROD)
        self.assertEqual(figures.researchers, 0)
        self.assertEqual(figures.identified_share, 0.0)
        self.assertEqual(figures.countries, 0)

    def test_anonymous_twins_use_still_counts_supernovae(self):
        figures = compute_figures([sel("SN 2011fe"), sel("SN 1998bw")], PROD)
        self.assertEqual(figures.twins_researchers, 0)
        self.assertEqual(figures.unique_supernovae_explored, 2)

    def test_twins_owner_list_names_only_twins_users_networks(self):
        rows = [
            cls("v1", owner="Classify Only Net"),
            sel("SN 2011fe", "v2", owner="Twins Net"),
        ]
        figures = compute_figures(rows, PROD)
        self.assertEqual(figures.twins_owners, {"Twins Net": 1})
        self.assertEqual(figures.classification_owners, {"Classify Only Net": 1})

    def test_researchers_and_countries_come_from_identified_classifications(self):
        rows = [
            cls("v1", country="US"),
            cls("v2", country="DE"),
            cls("v1", country="US"),
        ]
        figures = compute_figures(rows, PROD)
        self.assertEqual(figures.researchers, 2)
        self.assertEqual(figures.countries, 2)
        self.assertEqual(figures.events_per_visitor, {"v1": 2, "v2": 1})

    def test_an_empty_period_is_all_zeroes(self):
        figures = compute_figures([], PROD)
        self.assertEqual(figures.classifications, 0)
        self.assertEqual(figures.model_shares, {})
        self.assertEqual(figures.identified_share, 0.0)
        self.assertEqual(figures.unique_supernovae_explored, 0)


class FakeClient:
    def __init__(self, rows=None, error=None):
        self.rows = rows or []
        self.error = error
        self.calls = []

    def query_events(self, environment, start, end):
        self.calls.append((environment, start, end))
        if self.error:
            raise self.error
        return self.rows


class ExpiryTests(SimpleTestCase):
    NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)

    def test_a_period_inside_retention_has_no_cutoff(self):
        start = datetime(2026, 11, 1, tzinfo=timezone.utc)
        self.assertIsNone(command_module.expired_before(start, 90, self.NOW))

    def test_a_period_reaching_past_retention_names_the_cutoff(self):
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.assertEqual(
            command_module.expired_before(start, 90, self.NOW),
            datetime(2026, 9, 2, 12, 0, tzinfo=timezone.utc),
        )


class CommandTests(SimpleTestCase):
    def run_command(self, client, *args, stderr=None):
        out = io.StringIO()
        with mock.patch.object(
            command_module, "build_query_client", return_value=client
        ):
            call_command("usage_report", *args, stdout=out, stderr=stderr)
        return out.getvalue()

    def test_a_period_past_retention_warns_and_still_reports(self):
        err = io.StringIO()
        out = self.run_command(
            FakeClient([cls("v1")]),
            "--start",
            "2000-01-01",
            "--end",
            "2000-02-01",
            stderr=err,
        )
        self.assertIn("events are kept about 90 days", err.getvalue())
        self.assertIn("may have been deleted", err.getvalue())
        self.assertIn("served 1 classifications", out)

    def test_a_recent_period_has_no_warning(self):
        err = io.StringIO()
        today = datetime.now(timezone.utc)
        self.run_command(
            FakeClient([]),
            "--start",
            f"{today:%Y-%m-%d}",
            "--end",
            f"{today + timedelta(days=1):%Y-%m-%d}",
            stderr=err,
        )
        self.assertEqual(err.getvalue(), "")

    def test_prints_each_figure_against_its_sentence(self):
        rows = [cls("v1"), cls("v2", source="upload"), sel("SN 1998bw", "v1")]
        out = self.run_command(
            FakeClient(rows), "--start", "2026-01-01", "--end", "2027-01-01"
        )
        self.assertIn("served 2 classifications", out)
        self.assertIn("an estimated 2 distinct researchers", out)
        self.assertIn("at least", out)
        self.assertIn("1 supernovae by name", out)
        self.assertIn("1 uploaded spectra", out)
        self.assertIn("1 unique supernovae", out)
        self.assertIn("Example University", out)

    def test_prints_explorer_upload_searches(self):
        out = self.run_command(
            FakeClient([upload(3, "v1"), upload(4)]),
            "--start",
            "2026-01-01",
            "--end",
            "2027-01-01",
        )
        self.assertIn("2 times, with 7 uploaded spectra", out)

    def test_queries_prod_for_the_period_by_default(self):
        client = FakeClient([])
        self.run_command(client, "--start", "2026-01-01", "--end", "2027-01-01")
        self.assertEqual(
            client.calls,
            [
                (
                    PROD,
                    datetime(2026, 1, 1, tzinfo=timezone.utc),
                    datetime(2027, 1, 1, tzinfo=timezone.utc),
                )
            ],
        )

    def test_a_failed_query_exits_non_zero_without_naming_a_credential(self):
        client = FakeClient(error=InfluxQueryError("InfluxDB answered HTTP 401"))
        with self.assertRaises(CommandError) as raised:
            self.run_command(client, "--start", "2026-01-01", "--end", "2027-01-01")
        self.assertIn("HTTP 401", str(raised.exception))
        self.assertNotIn("password", str(raised.exception).lower())
