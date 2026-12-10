"""Print the usage figures for one reporting period.

Run where an InfluxDB credential that can read is configured, with the same
``ASTRODASH_USAGE_*`` variables the writer uses::

    python manage.py usage_report --start 2026-12-01 --end 2027-01-01

Events are kept only ``ASTRODASH_USAGE_RETENTION_DAYS`` days (90 by default),
so run it each month for the month just ended; a period that reaches back past
retention is reported with a warning, from the events still kept.

Each figure is printed beside the sentence of the funding-report paragraph it
fills, followed by the network owners for the reader to judge which are
research institutions, and the event count of each visitor ID.
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from django.core.management.base import BaseCommand, CommandError, CommandParser

from astrodash.config.settings import get_settings
from astrodash.core.usage.config import recording_state
from astrodash.core.usage.events import client_for
from astrodash.core.usage.report import Figures, compute_figures
from astrodash.infrastructure.usage.influx_client import InfluxClient, InfluxQueryError

QUERY_READ_TIMEOUT_SECONDS = 60.0


def build_query_client() -> InfluxClient:
    """Build a client from the usage settings.

    Returns:
        A client for the configured database.

    Raises:
        CommandError: If the usage settings are incomplete; the message names
            the missing variables only.
    """
    state = recording_state()
    if not state.enabled:
        raise CommandError(f"Cannot read usage events: {state.reason}")
    return client_for(
        state.config, read_timeout=QUERY_READ_TIMEOUT_SECONDS, pause_seconds=0.0
    )


def _date(text: str) -> datetime:
    try:
        return datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        raise CommandError(f"Not a date in YYYY-MM-DD form: {text!r}") from None


def expired_before(
    start: datetime, retention_days: int, now: Optional[datetime] = None
) -> Optional[datetime]:
    """Say where a period reaches back past retention.

    Args:
        start: The first moment of the requested period.
        retention_days: How long InfluxDB keeps events.
        now: The current time; the real time when omitted.

    Returns:
        The moment before which events have already been deleted, when the
        period starts before it, else ``None``.
    """
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=retention_days)
    return cutoff if start < cutoff else None


class Command(BaseCommand):
    """Print the funding-report usage figures for a period."""

    help = "Print the usage figures for the funding report for one period."

    def add_arguments(self, parser: CommandParser) -> None:
        """Declare the period and environment options.

        Args:
            parser: The command's argument parser.
        """
        parser.add_argument(
            "--start", required=True, help="First day, YYYY-MM-DD (UTC)."
        )
        parser.add_argument(
            "--end", required=True, help="Day after the last day, YYYY-MM-DD (UTC)."
        )
        parser.add_argument(
            "--environment",
            default="prod",
            help="Environment tag to report on (default: prod).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Read the period's events and print the figures.

        Raises:
            CommandError: If the dates are invalid, the settings are
                incomplete, or the read fails.
        """
        start, end = _date(options["start"]), _date(options["end"])
        if end <= start:
            raise CommandError("--end must be after --start")
        environment = options["environment"]
        retention_days = get_settings().usage_retention_days
        cutoff = expired_before(start, retention_days)
        if cutoff is not None:
            self.stderr.write(
                f"Warning: events are kept about {retention_days} days, so those "
                f"before {cutoff:%Y-%m-%d %H:%M} UTC may have been deleted. The "
                "figures below may cover only the rest of the period."
            )
        try:
            rows = build_query_client().query_events(environment, start, end)
        except InfluxQueryError as exc:
            raise CommandError(f"Reading usage events failed: {exc}") from None
        self._print(
            compute_figures(rows, environment),
            environment,
            options["start"],
            options["end"],
        )

    def _print(self, figures: Figures, environment: str, start: str, end: str) -> None:
        write = self.stdout.write
        write(
            f"Usage figures for {environment}, {start} up to "
            f"{end} (end date excluded)\n"
        )
        write(
            f"In this period AstroDash served {figures.classifications} "
            f"classifications to an estimated {figures.researchers} distinct "
            f"researchers at [at least N institutions: judge from the list below] "
            f"in at least {figures.countries} countries."
        )
        shares = ", ".join(
            f"{share:g} % from {model}" for model, share in figures.model_shares.items()
        )
        write(f"Of those classifications, {shares or 'none'}.")
        write(
            f"The researchers classified {figures.by_name_supernovae} supernovae by "
            f"name from WISeREP and {figures.uploaded_spectra} uploaded spectra."
        )
        write(
            f"An estimated {figures.twins_researchers} distinct researchers at "
            f"[at least N institutions: judge from the twins list below] in at "
            f"least {figures.twins_countries} countries used the Spectral Twins "
            f"explorer to explore {figures.unique_supernovae_explored} unique "
            f"supernovae."
        )
        write(
            f"They also searched for the twins of their own spectra "
            f"{figures.upload_searches} times, with {figures.upload_spectra} "
            f"uploaded spectra."
        )
        write(
            f"\n{figures.identified_share:g} % of events carry an identity; "
            "researcher, institution and country figures count only those.\n"
        )
        for title, owners in (
            ("Network owners of classifying visitors", figures.classification_owners),
            ("Network owners of Spectral Twins users", figures.twins_owners),
        ):
            write(f"{title} (distinct visitors):")
            for owner, count in owners.items():
                write(f"  {count:6d}  {owner}")
            write("")
        write("Events per visitor ID:")
        for visitor, count in figures.events_per_visitor.items():
            write(f"  {count:6d}  {visitor}")
