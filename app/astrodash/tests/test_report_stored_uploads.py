"""The stored-upload report counts old uploads and changes nothing."""

import base64
import hashlib
import io
import json
import os
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from astrodash.config.settings import Settings
from astrodash.management.commands import report_stored_uploads as command_module
from astrodash.models import SpectrumRecord


def make_session(data: dict) -> str:
    store = SessionStore()
    for key, value in data.items():
        store[key] = value
    store.create()
    return store.session_key


class ReportStoredUploadsTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name)
        self.spectra = self.data_dir / "spectra"
        self.spectra.mkdir()
        self.shipped_name = "shippedfile-0001.json"
        self.stored_names = ["storedupload-0001.json", "storedupload-0002.json"]
        (self.spectra / self.shipped_name).write_text("[1,2,3]")
        for name in self.stored_names:
            (self.spectra / name).write_text('{"x": [1], "y": [2]}')
        manifest = self.data_dir / "manifest.json"
        manifest.write_text(
            json.dumps(
                [{"path": f"spectra/{self.shipped_name}"}, {"path": "other/x.bin"}]
            )
        )
        self.settings = Settings(
            data_dir=str(self.data_dir), storage_dir=str(self.data_dir)
        )
        for patcher in (
            mock.patch.object(command_module, "MANIFEST_PATH", manifest),
            mock.patch.object(command_module, "get_settings", lambda: self.settings),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        # The migrations seed rows of their own; start from an empty table.
        SpectrumRecord.objects.all().delete()
        SpectrumRecord.objects.create(
            object_designation="UPLOADED-OBJ", x=[1, 2], y=[3, 4]
        )
        SpectrumRecord.objects.create(
            object_designation="BYNAME-OBJ", source_spectrum_id="12345", x=[1], y=[2]
        )
        self.upload_key = make_session(
            {
                "classify_uploaded_file": {
                    "content_b64": base64.b64encode(b"abc").decode()
                }
            }
        )
        self.processed_key = make_session({"classify_processed": {"x": [1]}})
        self.new_style_key = make_session(
            {"classify_uploaded_file": {"key": "k1", "name": "n", "type": "t"}}
        )
        Session.objects.create(
            session_key="garbage-session-key",
            session_data="not-a-signed-payload",
            expire_date=timezone.now() + timedelta(days=1),
        )

    def run_report(self) -> str:
        out = io.StringIO()
        call_command("report_stored_uploads", stdout=out)
        return out.getvalue()

    def snapshot(self) -> dict:
        files = {
            p.name: (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
            for p in self.spectra.iterdir()
        }
        rows = sorted(
            (r.id, json.dumps([r.x, r.y]), r.source_spectrum_id)
            for r in SpectrumRecord.objects.all()
        )
        sessions = sorted(
            (s.session_key, s.session_data, s.expire_date)
            for s in Session.objects.all()
        )
        return {"files": files, "rows": rows, "sessions": sessions}

    def test_prints_count_size_and_dates_for_each_place(self):
        out = self.run_report()
        self.assertIn("Stored upload files (by modification time): 2 (", out)
        self.assertIn(
            "Shipped data files under spectra/ (by modification time): 1 (", out
        )
        self.assertIn("Spectrum rows with no source id (by created_at): 1 (", out)
        self.assertIn("Sessions holding an upload (by expire_date): 2 (", out)
        self.assertIn(f"{2 * len('{\"x\": [1], \"y\": [2]}')} bytes", out)
        today = timezone.now().date().isoformat()
        self.assertIn(f"{today} to {today}", out)

    def test_by_name_row_and_new_style_session_are_not_counted(self):
        out = self.run_report()
        self.assertIn("Spectrum rows with no source id (by created_at): 1 (", out)
        self.assertIn("Sessions holding an upload (by expire_date): 2 (", out)

    def test_undecodable_session_is_counted(self):
        self.assertIn("Sessions that could not be decoded: 1", self.run_report())

    def test_missing_storage_directory_is_reported_not_raised(self):
        self.settings = Settings(
            data_dir=str(self.data_dir), storage_dir=str(self.data_dir / "absent")
        )
        out = self.run_report()
        self.assertIn("no spectra/ directory", out)
        self.assertIn("Stored upload files (by modification time): 0 (", out)

    def test_run_changes_nothing_and_names_nothing(self):
        before = self.snapshot()
        first = self.run_report()
        second = self.run_report()
        self.assertEqual(before, self.snapshot())
        self.assertEqual(first, second)
        for name in self.stored_names + [self.shipped_name]:
            self.assertNotIn(name, first)
        for key in (self.upload_key, self.processed_key, "garbage-session-key"):
            self.assertNotIn(key, first)
        self.assertNotIn("UPLOADED-OBJ", first)
