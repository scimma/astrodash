"""Tests for uploaded-spectrum DAEP twins search.

Models and reference bundles are built in temporary directories: a tiny
random-weight encoder from the repository's DAEP code, and a few reference
rows written the way ``prepare_twins_bundle`` writes them. CI has no data
volume, so nothing here reads ``/mnt/astrodash-data``.
"""

import datetime
import json
import os
import pickle
import tempfile
from pathlib import Path
from unittest import mock

import numpy as np
import torch
from django.test import SimpleTestCase

from astrodash.daep_inference import (
    DatasetUnavailable,
    load_encoder,
    matcher_for,
)
from astrodash.infrastructure.explorer import daep_bundle
from astrodash.infrastructure.ml.classifiers.daep.build import build_daep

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
