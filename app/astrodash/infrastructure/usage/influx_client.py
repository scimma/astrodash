"""Write usage events to InfluxDB over HTTPS, best effort.

The instance speaks the 1.x HTTP interface: ``POST /write`` with the database,
an optional retention policy and the timestamp precision as query parameters,
basic auth, and, from outside SCiMMA's network, a client certificate the proxy
requires.

A write never raises into its caller and is never retried. Each one is bounded
by a connect and a read timeout. A connection error, a timeout, an
authentication failure or a server error starts a pause during which writes
are skipped without a network call, so a slow or absent InfluxDB costs a
worker at most one bounded write per pause. A 400 means InfluxDB rejected the
payload itself; that is logged and starts no pause, because the next payload
may be fine.

Log lines give a count of events and the kind of failure, never the response
body, the event content or a credential. Certificate verification is left at
the library default; nothing here disables it.
"""

import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import requests

from astrodash.infrastructure.usage import USAGE_LOGGER_NAME
from astrodash.infrastructure.usage.line_protocol import MEASUREMENT

logger = logging.getLogger(USAGE_LOGGER_NAME)

WRITE_PATH = "/write"
QUERY_PATH = "/query"

# Rows read per query. A server may cap the rows one non-chunked query
# returns, so reads page through with LIMIT and OFFSET in pages this size.
QUERY_PAGE_ROWS = 10000


class InfluxQueryError(Exception):
    """Raised when a read from InfluxDB fails.

    The message names the kind of failure only, never a credential or a
    response body.
    """


def _influxql_string(value: str) -> str:
    """Quote a value as an InfluxQL string literal."""
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _rfc3339(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _influxql_identifier(name: str) -> str:
    """Quote a name as an InfluxQL identifier."""
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


_DURATION_PART = re.compile(r"(\d+)(h|m|s)")
_DURATION_SECONDS = {"h": 3600, "m": 60, "s": 1}


def parse_duration_seconds(text: str) -> Optional[int]:
    """Read an InfluxDB 1.x duration such as ``2160h0m0s`` as seconds.

    Args:
        text: The duration as ``SHOW RETENTION POLICIES`` prints it.

    Returns:
        The whole number of seconds, where 0 means kept forever, or ``None``
        when the text is not in the hours, minutes and seconds form.
    """
    parts = _DURATION_PART.findall(text or "")
    if not parts or "".join(n + u for n, u in parts) != text:
        return None
    return sum(int(number) * _DURATION_SECONDS[unit] for number, unit in parts)


@dataclass(frozen=True)
class RetentionPolicy:
    """One retention policy on the database.

    Attributes:
        name: The policy's name.
        seconds: How long it keeps data; 0 means forever, ``None`` that the
            duration could not be read.
        default: Whether writes without a policy go to it.
    """

    name: str
    seconds: Optional[int]
    default: bool


class InfluxClient:
    """Writes usage events best effort, and reads them back for the report.

    Writes never raise. Reads, used only by the ``usage_report`` command,
    raise :class:`InfluxQueryError`.
    """

    def __init__(
        self,
        *,
        url: str,
        database: str,
        username: str,
        password: str,
        retention_policy: Optional[str],
        cert_pair: Optional[Tuple[str, str]],
        connect_timeout: float,
        read_timeout: float,
        pause_seconds: float,
        session: Optional[requests.Session] = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Build the client.

        Args:
            url: Base URL of the InfluxDB HTTP interface, without a trailing
                slash.
            database: Database to write to.
            username: Basic-auth username.
            password: Basic-auth password.
            retention_policy: Retention policy to write under, or ``None`` for
                the database default.
            cert_pair: Client certificate and key paths, or ``None``.
            connect_timeout: Seconds allowed to connect.
            read_timeout: Seconds allowed between bytes of the response.
            pause_seconds: Seconds to skip writes after a failure.
            session: HTTP session; a new ``requests.Session`` when omitted.
            clock: Monotonic clock, injectable for tests.
        """
        self._url = url
        self._database = database
        self._auth = (username, password)
        self._retention_policy = retention_policy
        self._cert_pair = cert_pair
        self._timeout = (connect_timeout, read_timeout)
        self._pause_seconds = pause_seconds
        self._session = session or requests.Session()
        self._clock = clock
        self._paused_until = 0.0

    def _pause(self) -> None:
        self._paused_until = self._clock() + self._pause_seconds

    def write(self, lines: Sequence[str]) -> bool:
        """Send every line in one request.

        Args:
            lines: Line-protocol lines, one per event.

        Returns:
            True when InfluxDB accepted the write or there was nothing to
            write; False when the events were dropped, for any reason.
        """
        count = len(lines)
        if not count:
            return True
        if self._clock() < self._paused_until:
            logger.warning(
                "Dropped %d usage events: writes are paused after a failure", count
            )
            return False

        params = {"db": self._database, "precision": "ns"}
        if self._retention_policy:
            params["rp"] = self._retention_policy
        try:
            response = self._session.post(
                self._url + WRITE_PATH,
                params=params,
                data="\n".join(lines).encode("utf-8"),
                headers={"Content-Type": "text/plain; charset=utf-8"},
                auth=self._auth,
                cert=self._cert_pair,
                timeout=self._timeout,
            )
        except requests.RequestException as exc:
            self._pause()
            logger.warning(
                "Dropped %d usage events: InfluxDB unreachable (%s)",
                count,
                type(exc).__name__,
            )
            return False

        status = response.status_code
        if 200 <= status < 300:
            return True
        if status == 400:
            logger.warning(
                "InfluxDB rejected %d usage events (HTTP 400); not pausing", count
            )
            return False
        self._pause()
        logger.warning(
            "Dropped %d usage events: InfluxDB answered HTTP %d", count, status
        )
        return False

    def query_events(
        self, environment: str, start: datetime, end: datetime
    ) -> List[Dict[str, Any]]:
        """Read every usage event of one environment in a time range.

        Args:
            environment: The environment tag to select, e.g. ``"prod"``.
            start: Inclusive start of the range.
            end: Exclusive end of the range.

        Returns:
            One mapping per event, from column name (tags and fields, plus
            ``time`` in nanoseconds) to value; absent values are ``None``.

        Raises:
            InfluxQueryError: If any page of the read fails.
        """
        source = f'"{MEASUREMENT}"'
        if self._retention_policy:
            source = f'"{self._retention_policy}".{source}'
        base = (
            f'SELECT * FROM {source} WHERE "environment" = '
            f"{_influxql_string(environment)} AND time >= '{_rfc3339(start)}' "
            f"AND time < '{_rfc3339(end)}'"
        )
        rows: List[Dict[str, Any]] = []
        offset = 0
        while True:
            page = self._query(f"{base} LIMIT {QUERY_PAGE_ROWS} OFFSET {offset}")
            rows.extend(page)
            if len(page) < QUERY_PAGE_ROWS:
                return rows
            offset += QUERY_PAGE_ROWS

    def retention_policies(self) -> List[RetentionPolicy]:
        """List the retention policies on the configured database.

        Returns:
            Every policy, with its duration and whether it is the default.

        Raises:
            InfluxQueryError: If the read fails.
        """
        rows = self._query(
            f"SHOW RETENTION POLICIES ON {_influxql_identifier(self._database)}"
        )
        return [
            RetentionPolicy(
                name=str(row.get("name")),
                seconds=parse_duration_seconds(str(row.get("duration") or "")),
                default=bool(row.get("default")),
            )
            for row in rows
        ]

    def _query(self, statement: str) -> List[Dict[str, Any]]:
        try:
            response = self._session.get(
                self._url + QUERY_PATH,
                params={"db": self._database, "q": statement, "epoch": "ns"},
                auth=self._auth,
                cert=self._cert_pair,
                timeout=self._timeout,
            )
        except requests.RequestException as exc:
            raise InfluxQueryError(
                f"InfluxDB unreachable ({type(exc).__name__})"
            ) from None
        if response.status_code != 200:
            raise InfluxQueryError(f"InfluxDB answered HTTP {response.status_code}")
        try:
            results = response.json().get("results") or []
        except ValueError:
            raise InfluxQueryError("InfluxDB returned a response that is not JSON")
        rows: List[Dict[str, Any]] = []
        for result in results:
            if result.get("error"):
                raise InfluxQueryError("InfluxDB rejected the query")
            for series in result.get("series") or []:
                columns = series.get("columns") or []
                for values in series.get("values") or []:
                    rows.append(dict(zip(columns, values)))
        return rows
