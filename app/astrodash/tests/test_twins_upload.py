"""Tests for uploaded-spectrum DAEP twins search.

Models and reference bundles are built in temporary directories: a tiny
random-weight encoder from the repository's DAEP code, and a few reference
rows written the way ``prepare_twins_bundle`` writes them. CI has no data
volume, so nothing here reads ``/mnt/astrodash-data``.
"""

import datetime
import io
import json
import os
import pickle
import tempfile
import zipfile
from pathlib import Path
from unittest import mock

import numpy as np
import torch
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.files.uploadhandler import TemporaryFileUploadHandler
from django.middleware.csrf import _get_new_csrf_string
from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse

from astrodash.daep_inference import (
    DatasetUnavailable,
    load_encoder,
    matcher_for,
)
from astrodash.daep_upload_metadata import detect
from astrodash.infrastructure.explorer import daep_bundle
from astrodash.infrastructure.ml.classifiers.daep.build import build_daep
from astrodash.twins_upload_limits import (
    SLOT_KEY_PREFIX,
    CappedMemoryUploadHandler,
    UploadGate,
    UploadLimits,
    UploadRefused,
    browser_lock_key,
    read_uploads,
)
from astrodash.upload_preflight import check_fits_decoded_size, inspect_spectrum

TOKENS, DIM = 16, 64
TINY_CFG = {
    "bottleneck_length": TOKENS,
    "bottleneck_dim": DIM,
    "model_dim": 8,
    "num_heads": 2,
    "num_layers": 1,
    "ff_dim": 16,
    "dropout": 0.0,
    "selfattn": False,
    "concat": True,
    "cross_attn_only": False,
    "hidden_len": 8,
}
GRID = np.arange(3202.5, 9800, 5, dtype=np.float32)


def save_checkpoint(path: Path, extra: dict | None = None) -> None:
    """Save a tiny phase-off checkpoint in the shape the training run writes."""
    torch.manual_seed(0)
    model = build_daep(TINY_CFG)
    payload = {"cfg": TINY_CFG, "state_dict": model.state_dict(), "use_phase": False}
    payload.update(extra or {})
    path.parent.mkdir(parents=True, exist_ok=True)
    torch.save(payload, path)


def write_reference(
    server: Path, public: Path, latents: np.ndarray, bundle_id: str
) -> None:
    """Write a server bundle and a matching public descriptor."""
    server.mkdir(parents=True, exist_ok=True)
    public.mkdir(parents=True, exist_ok=True)
    np.save(
        server / daep_bundle.LATENTS_FILENAME, daep_bundle.normalize_tokens(latents)
    )
    n = len(latents)
    np.savez(
        server / daep_bundle.INDEX_FILENAME,
        Y=np.zeros((n, 2), dtype=np.float32),
        spec_id=np.asarray([str(i) for i in range(n)]),
        sn=np.asarray([f"SN{i}" for i in range(n)]),
        bundle_id=np.asarray(bundle_id),
    )
    (public / daep_bundle.DESCRIPTOR_FILENAME).write_text(
        json.dumps(descriptor(bundle_id, n))
    )


def descriptor(bundle_id: str, n: int = 3) -> dict:
    """A public bundle descriptor the explorer would accept."""
    return {
        "schema": daep_bundle.BUNDLE_SCHEMA,
        "bundle_id": bundle_id,
        "N": n,
        "K": 2,
        "W": 4,
        "files": {daep_bundle.META_FILENAME: 100, daep_bundle.SPECTRA_FILENAME: 108},
    }


class DatasetFixture:
    """Temporary model, server and public directories for all three datasets."""

    def __init__(self, root: Path):
        self.root = root
        self.env = {}
        rng = np.random.default_rng(1)
        self.latents = {}
        for dataset in daep_bundle.TWINS_DATASETS:
            base = root / dataset.id
            encoder = base / "encoder.pt"
            save_checkpoint(encoder)
            latents = rng.normal(size=(3, TOKENS, DIM)).astype(np.float32)
            self.latents[dataset.id] = latents
            write_reference(
                base / "server", base / "public", latents, "bundle-" + dataset.id
            )
            self.env["ASTRODASH_" + dataset.dir_setting.upper()] = str(base / "public")
            self.env["ASTRODASH_" + dataset.server_dir_setting.upper()] = str(
                base / "server"
            )
            self.env["ASTRODASH_" + dataset.encoder_setting.upper()] = str(encoder)

    def base(self, dataset_id: str) -> Path:
        return self.root / dataset_id


class EncoderLoadingTests(SimpleTestCase):
    def test_checkpoint_loads_weights_only_and_embeds_a_spectrum(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "encoder.pt"
            save_checkpoint(path)
            encoder = load_encoder(path)
            flux = np.ones_like(GRID)
            z = encoder.encode(GRID, flux, np.ones_like(GRID, dtype=bool))
        self.assertEqual(z.shape, (TOKENS, DIM))
        self.assertTrue(np.isfinite(z).all())

    def test_checkpoint_holding_an_arbitrary_object_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "encoder.pt"
            save_checkpoint(path, {"payload": datetime.date(2020, 1, 1)})
            with self.assertRaises(DatasetUnavailable):
                load_encoder(path)

    def test_plain_pickle_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "encoder.pt"
            path.write_bytes(pickle.dumps({"cfg": TINY_CFG, "hook": os.getcwd}))
            with self.assertRaises(DatasetUnavailable):
                load_encoder(path)


class MatcherTests(SimpleTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = DatasetFixture(Path(tmp.name))
        patcher = mock.patch.dict(os.environ, self.data.env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_query_equal_to_a_reference_row_ranks_that_row_first(self):
        matcher = matcher_for("observer_frame")
        query = self.data.latents["observer_frame"][2]
        twins = matcher.twins(query, k=3)
        self.assertEqual(twins[0]["reference_index"], 2)
        self.assertAlmostEqual(twins[0]["cosine_similarity"], 1.0, places=5)
        self.assertEqual(len(twins), 3)

    def test_similarity_is_the_explorer_metric(self):
        matcher = matcher_for("rest_frame")
        latents = self.data.latents["rest_frame"]
        reference = daep_bundle.normalize_tokens(latents)
        query = daep_bundle.normalize_tokens(latents[:1])[0]
        expected = 1.0 - daep_bundle.latent_distances(reference, query, TOKENS)
        twins = {
            t["reference_index"]: t["cosine_similarity"]
            for t in matcher.twins(latents[0], k=3)
        }
        for i in range(3):
            self.assertAlmostEqual(twins[i], float(expected[i]), places=5)

    def test_a_missing_encoder_disables_only_that_dataset(self):
        (self.data.base("multi_object_rest") / "encoder.pt").unlink()
        with self.assertRaises(DatasetUnavailable):
            matcher_for("multi_object_rest")
        self.assertEqual(
            matcher_for("rest_frame").twins(self.data.latents["rest_frame"][1], k=1)[0][
                "reference_index"
            ],
            1,
        )

    def test_a_server_bundle_from_another_run_is_refused(self):
        base = self.data.base("observer_frame")
        (base / "public" / daep_bundle.DESCRIPTOR_FILENAME).write_text(
            json.dumps(descriptor("different"))
        )
        with self.assertRaises(DatasetUnavailable):
            matcher_for("observer_frame")

    def test_an_unknown_dataset_is_refused(self):
        with self.assertRaises(DatasetUnavailable):
            matcher_for("no_such_dataset")


LOCMEM_CACHE = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "twins-upload-tests",
    }
}


def spectrum_text(rows: int = 40, pad: int = 0) -> bytes:
    """A small two-column ASCII spectrum, optionally padded with comment lines."""
    lines = [f"{4000 + 10 * i} {1.0 + 0.01 * i}" for i in range(rows)]
    return ("\n".join(lines) + "\n" + "#" * pad).encode()


def zip_of(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def mark_encrypted(data: bytes, name: bytes) -> bytes:
    """Set the encryption flag on one entry; Python's writer always clears it."""
    out = bytearray(data)
    for signature, flag_offset, name_offset in (
        (b"PK\x03\x04", 6, 30),
        (b"PK\x01\x02", 8, 46),
    ):
        start = 0
        while (start := out.find(signature, start)) != -1:
            if out[start + name_offset : start + name_offset + len(name)] == name:
                out[start + flag_offset] |= 0x1
            start += 4
    return bytes(out)


@override_settings(CACHES=LOCMEM_CACHE)
class UploadLimitViewTests(SimpleTestCase):
    match_url = reverse("astrodash:twins_upload_match")
    preview_url = reverse("astrodash:twins_upload_preflight")

    def setUp(self):
        cache.clear()
        self.client = Client(enforce_csrf_checks=True)
        self.token = _get_new_csrf_string()
        self.client.cookies["csrftoken"] = self.token
        run = mock.patch(
            "astrodash.daep_upload_runtime.run_uploads",
            return_value=[{"status": "matched"}],
        )
        self.run_uploads = run.start()
        self.addCleanup(run.stop)

    def post(self, files, url=None, token=True, env=None):
        data = {"spectra": files, "dataset": "rest_frame"}
        headers = {"HTTP_X_CSRFTOKEN": self.token} if token else {}
        with mock.patch.dict(os.environ, env or {}):
            return self.client.post(url or self.match_url, data, **headers)

    def test_too_many_files_is_refused_naming_the_limit(self):
        files = [SimpleUploadedFile(f"s{i}.txt", spectrum_text()) for i in range(3)]
        response = self.post(files, env={"ASTRODASH_TWINS_UPLOAD_MAX_FILES": "2"})
        self.assertEqual(response.status_code, 413)
        self.assertIn("up to 2 files", response.json()["error"])
        self.run_uploads.assert_not_called()

    def test_an_oversized_declared_length_is_refused_before_parsing(self):
        receive = mock.patch.object(
            CappedMemoryUploadHandler, "receive_data_chunk", autospec=True
        )
        with receive as received:
            response = self.post(
                [SimpleUploadedFile("big.txt", spectrum_text(pad=5000))],
                env={"ASTRODASH_TWINS_UPLOAD_MAX_REQUEST_BYTES": "1000"},
            )
        self.assertEqual(response.status_code, 413)
        received.assert_not_called()
        self.run_uploads.assert_not_called()

    def test_an_accepted_upload_creates_no_temporary_file(self):
        big = SimpleUploadedFile("big.txt", spectrum_text(pad=3 * 1024 * 1024))
        with mock.patch.object(
            TemporaryFileUploadHandler,
            "new_file",
            side_effect=AssertionError("spooled"),
        ):
            response = self.post([big])
        self.assertEqual(response.status_code, 200)
        self.run_uploads.assert_called_once()

    def test_a_request_without_a_csrf_token_is_refused(self):
        response = self.post(
            [SimpleUploadedFile("s.txt", spectrum_text())], token=False
        )
        self.assertEqual(response.status_code, 403)
        self.run_uploads.assert_not_called()

    def test_a_request_within_the_limits_reaches_inference(self):
        response = self.post([SimpleUploadedFile("s.txt", spectrum_text())])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["matched"], 1)
        self.run_uploads.assert_called_once()

    def test_preview_applies_the_same_limits(self):
        files = [SimpleUploadedFile(f"s{i}.txt", spectrum_text()) for i in range(3)]
        response = self.post(
            files, url=self.preview_url, env={"ASTRODASH_TWINS_UPLOAD_MAX_FILES": "2"}
        )
        self.assertEqual(response.status_code, 413)


@override_settings(CACHES=LOCMEM_CACHE)
class DecompressedBudgetTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_compressible_zips_over_the_budget_are_refused_before_inference(self):
        zips = [
            SimpleUploadedFile(
                f"z{i}.zip", zip_of({f"s{i}.txt": spectrum_text(pad=60_000)})
            )
            for i in range(3)
        ]
        client = Client()
        with mock.patch.dict(
            os.environ, {"ASTRODASH_TWINS_UPLOAD_MAX_DECOMPRESSED_BYTES": "100000"}
        ), mock.patch("astrodash.daep_upload_runtime.matcher_for") as matcher:
            response = client.post(
                reverse("astrodash:twins_upload_match"),
                {"spectra": zips, "dataset": "rest_frame"},
            )
        self.assertEqual(response.status_code, 413)
        self.assertIn("after unzipping", response.json()["error"])
        matcher.return_value.encode.assert_not_called()

    def test_unsafe_nested_and_oversized_members_are_handled_per_member(self):
        limits = UploadLimits(
            max_request_bytes=10**7,
            max_files=5,
            max_file_bytes=2000,
            max_members=10,
            max_decompressed_bytes=10**7,
        )
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("../evil.txt", spectrum_text())
            archive.writestr("locked.txt", spectrum_text())
            archive.writestr("inner.zip", zip_of({"x.txt": spectrum_text()}))
            archive.writestr("big.txt", spectrum_text(pad=5000))
            archive.writestr("good.txt", spectrum_text())
        data = mark_encrypted(buffer.getvalue(), b"locked.txt")
        rows = dict(read_uploads([("bundle.zip", data)], limits))
        self.assertEqual(rows["../evil.txt"], b"")
        self.assertEqual(rows["locked.txt"], b"")
        self.assertEqual(rows["big.txt"], b"")
        self.assertNotIn("inner.zip", rows)
        self.assertEqual(rows["good.txt"], spectrum_text())

    def test_too_many_zip_entries_refuses_the_request(self):
        limits = UploadLimits(10**7, 5, 10**6, 2, 10**7)
        data = zip_of({f"s{i}.txt": spectrum_text() for i in range(3)})
        with self.assertRaises(UploadRefused):
            list(read_uploads([("many.zip", data)], limits))


@override_settings(CACHES=LOCMEM_CACHE)
class UploadGateTests(SimpleTestCase):
    match_url = reverse("astrodash:twins_upload_match")

    def setUp(self):
        cache.clear()
        run = mock.patch(
            "astrodash.daep_upload_runtime.run_uploads",
            return_value=[{"status": "matched"}],
        )
        self.run_uploads = run.start()
        self.addCleanup(run.stop)

    def browser(self):
        """A client with its own CSRF cookie and no session cookie."""
        client = Client(enforce_csrf_checks=True)
        token = _get_new_csrf_string()
        client.cookies["csrftoken"] = token
        return client, token

    def post(self, client, token, url=None, env=None):
        data = {"spectra": [SimpleUploadedFile("s.txt", spectrum_text())]}
        with mock.patch.dict(os.environ, env or {}):
            return client.post(url or self.match_url, data, HTTP_X_CSRFTOKEN=token)

    def test_a_second_upload_from_the_same_browser_waits(self):
        client, token = self.browser()
        cache.add(browser_lock_key(token), 1, 60)
        response = self.post(client, token)
        self.assertEqual(response.status_code, 409)
        self.run_uploads.assert_not_called()
        self.assertIsNotNone(cache.get(browser_lock_key(token)))

    def test_a_preview_from_the_same_browser_also_waits(self):
        client, token = self.browser()
        cache.add(browser_lock_key(token), 1, 60)
        response = self.post(
            client, token, url=reverse("astrodash:twins_upload_preflight")
        )
        self.assertEqual(response.status_code, 409)

    def test_another_browser_uploads_while_one_is_running(self):
        _, first = self.browser()
        cache.add(browser_lock_key(first), 1, 60)
        client, token = self.browser()
        response = self.post(
            client, token, env={"ASTRODASH_TWINS_UPLOAD_MAX_CONCURRENT": "2"}
        )
        self.assertEqual(response.status_code, 200)

    def test_a_failed_upload_releases_its_lock_and_slot(self):
        client, token = self.browser()
        self.run_uploads.side_effect = RuntimeError("model failed")
        self.assertEqual(self.post(client, token).status_code, 422)
        self.run_uploads.side_effect = None
        self.assertEqual(self.post(client, token).status_code, 200)
        self.assertIsNone(cache.get(browser_lock_key(token)))
        self.assertIsNone(cache.get(SLOT_KEY_PREFIX + "0"))

    def test_uploads_over_the_site_ceiling_are_told_the_service_is_busy(self):
        cache.add(SLOT_KEY_PREFIX + "0", 1, 60)
        client, token = self.browser()
        response = self.post(
            client, token, env={"ASTRODASH_TWINS_UPLOAD_MAX_CONCURRENT": "1"}
        )
        self.assertEqual(response.status_code, 503)
        self.assertIn("busy", response.json()["error"])
        self.run_uploads.assert_not_called()
        self.assertIsNone(cache.get(browser_lock_key(token)))

    def test_the_cache_key_holds_no_raw_cookie_value(self):
        client, token = self.browser()
        keys = []
        real_add = cache.add

        def record(key, *args, **kwargs):
            keys.append(key)
            return real_add(key, *args, **kwargs)

        with mock.patch.object(cache, "add", side_effect=record):
            self.post(client, token)
        self.assertTrue(keys)
        self.assertFalse(any(token in key for key in keys))

    def test_an_unreachable_cache_lets_the_upload_through(self):
        client, token = self.browser()
        with mock.patch.object(
            cache, "add", side_effect=ConnectionError("no redis")
        ), self.assertLogs("astrodash.twins_upload_limits", level="WARNING"):
            response = self.post(client, token)
        self.assertEqual(response.status_code, 200)


def fits_bytes(hdu) -> bytes:
    """Serialize one extension HDU behind an empty primary HDU."""
    from astropy.io import fits

    buffer = io.BytesIO()
    fits.HDUList([fits.PrimaryHDU(), hdu]).writeto(buffer)
    return buffer.getvalue()


class FitsDecodedSizeTests(SimpleTestCase):
    def test_a_tile_compressed_image_is_refused_without_decoding(self):
        from astropy.io import fits

        raw = fits_bytes(
            fits.CompImageHDU(
                np.zeros((2000, 5000), dtype=np.float64), compression_type="GZIP_1"
            )
        )
        self.assertLess(len(raw), 2_000_000)
        result = inspect_spectrum("bomb.fits", raw)
        self.assertEqual(result.status, "rejected")
        self.assertIn("FITS_", result.reason)
        with self.assertRaises(ValueError):
            detect("bomb.fits", raw)

    def test_an_hdu_declaring_more_than_the_file_limit_is_refused(self):
        from astropy.io import fits

        raw = fits_bytes(fits.ImageHDU(np.zeros(3000, dtype=np.float64)))
        with fits.open(io.BytesIO(raw), memmap=False) as hdul, mock.patch.dict(
            os.environ, {"ASTRODASH_TWINS_UPLOAD_MAX_FILE_BYTES": "10000"}
        ):
            with self.assertRaises(ValueError) as caught:
                check_fits_decoded_size(hdul)
        self.assertIn("FITS_DECODED_TOO_LARGE", str(caught.exception))

    def test_a_small_spectrum_table_still_parses(self):
        from astropy.io import fits

        wave = np.linspace(4000, 8000, 50)
        table = fits.BinTableHDU.from_columns(
            [
                fits.Column(name="wavelength", format="D", array=wave),
                fits.Column(name="flux", format="D", array=np.ones(50)),
            ]
        )
        result = inspect_spectrum("ok.fits", fits_bytes(table))
        self.assertEqual(result.status, "parsed", result.reason)


class TotalSpectraTests(SimpleTestCase):
    def test_spectra_spread_over_several_zips_are_capped_per_request(self):
        limits = UploadLimits(10**7, 5, 10**6, 250, 10**7, max_spectra=4)
        zips = [
            (f"z{i}.zip", zip_of({f"s{i}-{j}.txt": spectrum_text() for j in range(3)}))
            for i in range(2)
        ]
        with self.assertRaises(UploadRefused) as caught:
            list(read_uploads(zips, limits))
        self.assertIn("at most 4 spectra", str(caught.exception))

    def test_a_request_at_the_cap_is_read(self):
        limits = UploadLimits(10**7, 5, 10**6, 250, 10**7, max_spectra=3)
        rows = list(
            read_uploads(
                [("z.zip", zip_of({f"s{j}.txt": spectrum_text() for j in range(3)}))],
                limits,
            )
        )
        self.assertEqual(len(rows), 3)


class CorruptMemberTests(SimpleTestCase):
    def test_a_damaged_member_is_rejected_alone(self):
        good = spectrum_text()
        data = bytearray(zip_of({"bad.txt": spectrum_text(pad=4000), "good.txt": good}))
        # Corrupt the first member's compressed bytes, after its local header.
        start = data.find(b"bad.txt") + len("bad.txt") + 20
        for i in range(start, start + 40):
            data[i] ^= 0xFF
        limits = UploadLimits(10**7, 5, 10**6, 10, 10**7)
        rows = dict(read_uploads([("damaged.zip", bytes(data))], limits))
        self.assertEqual(rows["bad.txt"], b"")
        self.assertEqual(rows["good.txt"], good)


def realistic_spectrum() -> bytes:
    """A smooth two-column ASCII spectrum covering the training range."""
    wave = np.arange(3300.0, 9700.0, 2.5)
    flux = 1.0 + 0.2 * np.sin(wave / 300.0)
    return "\n".join(f"{w:.1f} {f:.5f}" for w, f in zip(wave, flux)).encode()


class RunUploadsTests(SimpleTestCase):
    """The upload pipeline end to end: parse, preprocess, encode and rank."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = DatasetFixture(Path(tmp.name))
        patcher = mock.patch.dict(os.environ, self.data.env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_spectrum_is_matched_and_a_bad_file_is_rejected(self):
        from astrodash.daep_upload_runtime import run_uploads

        rows = run_uploads(
            [("sn.txt", realistic_spectrum()), ("notes.dat", b"not a spectrum")],
            mode="rest_frame",
        )
        matched, rejected = rows
        self.assertEqual(matched["status"], "matched", matched.get("reason"))
        self.assertEqual(len(matched["twins"]), 3)
        self.assertEqual(len(matched["flux"]), 1320)
        self.assertEqual(len(matched["mask"]), 1320)
        self.assertEqual(rejected["status"], "rejected")
        self.assertTrue(rejected["reason"])

    def test_an_unavailable_dataset_fails_the_whole_request(self):
        from astrodash.daep_upload_runtime import run_uploads

        (self.data.base("observer_frame") / "encoder.pt").unlink()
        with self.assertRaises(DatasetUnavailable), self.assertLogs(
            "astrodash.daep_upload_runtime", level="WARNING"
        ):
            run_uploads([("sn.txt", realistic_spectrum())], mode="observer_frame")


@override_settings(CACHES=LOCMEM_CACHE)
class GateCacheFailureTests(SimpleTestCase):
    def test_a_cache_error_after_the_browser_lock_releases_it(self):
        cache.clear()
        token = "a" * 32
        real_add = cache.add

        def fail_on_slot(key, *args, **kwargs):
            if key.startswith(SLOT_KEY_PREFIX):
                raise ConnectionError("redis went away")
            return real_add(key, *args, **kwargs)

        gate = UploadGate(token)
        with mock.patch.object(cache, "add", side_effect=fail_on_slot), self.assertLogs(
            "astrodash.twins_upload_limits", level="WARNING"
        ):
            self.assertIsNone(gate.enter())
        self.assertIsNone(cache.get(browser_lock_key(token)))


class DefaultLimitsTests(SimpleTestCase):
    def test_default_limits_are_the_measured_sizing(self):
        limits = UploadLimits.from_settings()
        self.assertEqual(limits.max_request_bytes, 32 * 1024 * 1024)
        self.assertEqual(limits.max_decompressed_bytes, 32 * 1024 * 1024)
        self.assertEqual(limits.max_file_bytes, 16 * 1024 * 1024)
        self.assertEqual(limits.max_spectra, 250)
        # 250 typical ~50 KB spectra must fit inside the request budget.
        self.assertLess(250 * 50 * 1024, limits.max_decompressed_bytes)
