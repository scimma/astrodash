"""Report the uploads that were stored before uploads stopped being kept.

Before the change that stopped storing uploads, a user's spectrum could sit in
three places: a JSON file under ``spectra/`` in the storage directory, a row
in the ``astrodash_spectra`` table with no source spectrum id, and the
session row that backed the classify page's re-run copy. This command counts
what is there. It only reads: it deletes and modifies nothing, and it prints
totals, sizes and date ranges, never a file name, session key, object
designation or any content.
"""

import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from django.conf import settings as django_settings
from django.contrib.sessions.models import Session
from django.core.management.base import BaseCommand
from django.db import connection, transaction

from astrodash.config.settings import get_settings
from astrodash.models import SpectrumRecord

logger = logging.getLogger(__name__)

MANIFEST_PATH = Path(django_settings.BASE_DIR) / "entrypoints" / "astrodash-data.json"
SPECTRA_SUBDIR = "spectra"
UPLOAD_KEY = "classify_uploaded_file"
PROCESSED_KEY = "classify_processed"


@dataclass
class Tally:
    """A count, a total size in bytes and the span of the dates seen."""

    count: int = 0
    size: int = 0
    oldest: Optional[datetime] = None
    newest: Optional[datetime] = None

    def add(self, size: int, when: Optional[datetime]) -> None:
        """Add one item to the tally.

        Args:
            size: The item's size in bytes.
            when: The item's date, or None when it has none.
        """
        self.count += 1
        self.size += size
        if when is not None:
            if self.oldest is None or when < self.oldest:
                self.oldest = when
            if self.newest is None or when > self.newest:
                self.newest = when

    def render(self, label: str) -> str:
        """Format the tally as one report line.

        Args:
            label: What the tally counts.

        Returns:
            The line to print.
        """
        if self.oldest is None:
            span = "no dates"
        else:
            span = (
                f"{self.oldest.date().isoformat()} to {self.newest.date().isoformat()}"
            )
        return f"{label}: {self.count} ({self.size} bytes; {span})"


def _shipped_paths(manifest_path: Path, data_dir: str) -> set[str]:
    """Resolve the manifest's spectra files to real paths.

    Args:
        manifest_path: The data manifest, a JSON list of objects with a path.
        data_dir: The directory the manifest paths are relative to.

    Returns:
        The real paths of the manifest entries under ``spectra/``.
    """
    with open(manifest_path, encoding="utf-8") as handle:
        entries = json.load(handle)
    prefix = SPECTRA_SUBDIR + "/"
    return {
        os.path.realpath(os.path.join(data_dir, entry["path"]))
        for entry in entries
        if str(entry.get("path", "")).startswith(prefix)
    }


def _scan_files(storage_dir: str, shipped: set[str]) -> tuple[Tally, Tally, bool]:
    """Count the files under the storage directory's ``spectra/``.

    Args:
        storage_dir: The storage directory.
        shipped: Real paths of the files the data manifest names.

    Returns:
        The shipped tally, the stored-upload tally, and whether the spectra
        directory was missing.
    """
    root = os.path.join(storage_dir, SPECTRA_SUBDIR)
    shipped_tally, stored_tally = Tally(), Tally()
    if not os.path.isdir(root):
        return shipped_tally, stored_tally, True
    for dirpath, _dirs, names in os.walk(root):
        for name in names:
            path = os.path.join(dirpath, name)
            try:
                info = os.stat(path)
            except OSError:
                continue
            when = datetime.fromtimestamp(info.st_mtime, tz=timezone.utc)
            target = (
                shipped_tally if os.path.realpath(path) in shipped else stored_tally
            )
            target.add(info.st_size, when)
    return shipped_tally, stored_tally, False


def _scan_rows() -> Tally:
    """Count spectrum rows that have no source spectrum id.

    Returns:
        The tally, sized by the length of each row's stored x and y JSON and
        dated by ``created_at``.
    """
    tally = Tally()
    rows = (
        SpectrumRecord.objects.filter(source_spectrum_id__isnull=True)
        | SpectrumRecord.objects.filter(source_spectrum_id="")
    ).only("x", "y", "created_at")
    for row in rows.iterator(chunk_size=200):
        size = len(json.dumps(row.x)) + len(json.dumps(row.y))
        tally.add(size, row.created_at)
    return tally


def _holds_upload(data: dict[str, Any]) -> bool:
    """Tell whether decoded session data holds a legacy upload.

    Args:
        data: The decoded session.

    Returns:
        True when the session carries the file bytes or the processed arrays.
    """
    uploaded = data.get(UPLOAD_KEY)
    if isinstance(uploaded, dict) and "content_b64" in uploaded:
        return True
    return PROCESSED_KEY in data


def _scan_sessions() -> tuple[Tally, int]:
    """Count session rows that hold a legacy upload.

    Returns:
        The tally, sized by the length of ``session_data`` and dated by
        ``expire_date``, and the number of rows that could not be decoded.
    """
    tally = Tally()
    undecodable = 0
    for session in Session.objects.all().iterator(chunk_size=200):
        # Django's get_decoded() returns {} for a bad signature or corrupt
        # data, and a stored session is never empty, so {} means undecodable.
        data = session.get_decoded()
        if not data:
            undecodable += 1
        elif _holds_upload(data):
            tally.add(len(session.session_data), session.expire_date)
    return tally, undecodable


class Command(BaseCommand):
    """Print what is stored from uploads made before they stopped being kept."""

    help = (
        "Report the uploads stored before uploads stopped being kept: files, "
        "spectrum rows and sessions. Read-only; deletes nothing."
    )

    def handle(self, *args: Any, **options: Any) -> None:
        """Scan the three places and print the report.

        Args:
            *args: Unused positional arguments.
            **options: Parsed command options.
        """
        config = get_settings()
        out = self.stdout.write

        try:
            shipped = _shipped_paths(MANIFEST_PATH, config.data_dir)
        except (OSError, ValueError, KeyError, AttributeError):
            shipped = set()
            out("Data manifest could not be read; no file is counted as shipped.")
        shipped_tally, stored_tally, missing = _scan_files(config.storage_dir, shipped)

        # Read only: the transaction is read-only where the database supports
        # it and is always rolled back.
        with transaction.atomic():
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION READ ONLY")
            rows = _scan_rows()
            sessions, undecodable = _scan_sessions()
            transaction.set_rollback(True)

        out("Stored upload report (nothing was deleted or changed)")
        if missing:
            out("Storage directory has no spectra/ directory: files not counted.")
        out(stored_tally.render("Stored upload files (by modification time)"))
        out(
            shipped_tally.render(
                "Shipped data files under spectra/ (by modification time)"
            )
        )
        out(rows.render("Spectrum rows with no source id (by created_at)"))
        out(sessions.render("Sessions holding an upload (by expire_date)"))
        out(f"Sessions that could not be decoded: {undecodable}")
