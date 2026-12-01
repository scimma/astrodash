"""DAEP inference for uploaded spectra: embed, then rank the reference twins.

Preprocessing contract: ``wave`` is exactly the model's training wavelength
grid; ``flux`` is the model-specific normalized, dereddened and resampled flux;
``valid`` is True for an observed, unmasked wavelength bin. Do not feed
unprocessed spectra.

Each dataset's encoder and reference latents come from settings. The reference
latents are the server half of the dataset's bundle, written by
``prepare_twins_bundle``: aligned to the public bundle's rows and
token-normalized. They are scored with the same metric as the explorer's
precomputed twins, so an uploaded spectrum's twins agree with the twins the
explorer already shows.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from threading import Lock
from typing import Any

import numpy as np
import torch

from astrodash.config.settings import get_settings
from astrodash.daep_phase_off import patch_model_no_phase
from astrodash.infrastructure.explorer import daep_bundle
from astrodash.infrastructure.ml.classifiers.daep.build import build_daep
from astrodash.infrastructure.ml.classifiers.utils import torch_load

logger = logging.getLogger(__name__)

LATENT_SIZE = 1024
TRAINING_GRID = np.arange(3202.5, 9800, 5, dtype=np.float32)
MIN_VALID_BINS = 10


class DatasetUnavailable(RuntimeError):
    """Raised when a dataset's model or reference files cannot be used."""


class DaepEncoder:
    """A frozen DAEP encoder that embeds one preprocessed spectrum at a time."""

    def __init__(self, model: torch.nn.Module, tokens: int, dim: int):
        self.model = model
        self.tokens = tokens
        self.dim = dim
        self._lock = Lock()

    def encode(
        self, wave: np.ndarray, flux: np.ndarray, valid: np.ndarray
    ) -> np.ndarray:
        """Embed one spectrum on the training grid.

        Args:
            wave: Wavelength bin centers; must equal the training grid.
            flux: Preprocessed flux, finite everywhere.
            valid: True for observed, unmasked bins.

        Returns:
            The latent tokens, shape ``(tokens, dim)``.

        Raises:
            ValueError: If the inputs do not match the training contract.
        """
        wave = np.asarray(wave, dtype=np.float32).reshape(-1)
        flux = np.asarray(flux, dtype=np.float32).reshape(-1)
        valid = np.asarray(valid, dtype=bool).reshape(-1)
        if wave.shape != flux.shape or flux.shape != valid.shape:
            raise ValueError("wave, flux and validity mask must have the same length")
        if wave.size != TRAINING_GRID.size or not np.allclose(
            wave, TRAINING_GRID, rtol=0, atol=1e-3
        ):
            raise ValueError(
                "Wavelength grid does not match the 3202.5-9797.5 A training bin centers"
            )
        if np.count_nonzero(valid) < MIN_VALID_BINS:
            raise ValueError(f"Fewer than {MIN_VALID_BINS} valid bins")
        if not np.isfinite(flux).all():
            raise ValueError("Flux must be finite everywhere, including masked bins")
        batch = {
            "flux": torch.from_numpy(flux[None]),
            "wavelength": torch.from_numpy(wave[None]),
            # The model's mask marks bins to ignore.
            "mask": torch.from_numpy((~valid)[None]),
            "phase": torch.tensor([float("nan")], dtype=torch.float32),
        }
        with self._lock, torch.inference_mode():
            z = self.model.encoder.encode_raw(batch)
        out = z.detach().float().cpu().numpy().reshape(self.tokens, self.dim)
        if not np.isfinite(out).all():
            raise ValueError("Encoder returned a non-finite representation")
        return out


def load_encoder(path: Path) -> DaepEncoder:
    """Load a phase-off DAEP checkpoint without running pickled code.

    Args:
        path: The checkpoint written by the training run.

    Returns:
        The encoder, in evaluation mode on the CPU.

    Raises:
        DatasetUnavailable: If the file is missing, needs full unpickling, or
            does not hold a usable DAEP checkpoint.
    """
    path = Path(path)
    if not path.is_file():
        raise DatasetUnavailable(f"DAEP encoder not installed: {path}")
    try:
        ckpt = torch_load(str(path), map_location="cpu", weights_only=True)
    except Exception as exc:
        raise DatasetUnavailable(
            f"DAEP encoder {path.name} could not be loaded safely ({type(exc).__name__})"
        ) from exc
    if not isinstance(ckpt, dict) or not {"cfg", "state_dict"} <= ckpt.keys():
        raise DatasetUnavailable(
            f"DAEP encoder {path.name} is missing cfg or state_dict"
        )
    cfg: dict[str, Any] = ckpt["cfg"]
    tokens, dim = int(cfg["bottleneck_length"]), int(cfg["bottleneck_dim"])
    if tokens * dim != LATENT_SIZE:
        raise DatasetUnavailable(
            f"DAEP encoder {path.name} has a {tokens * dim}-D latent, expected {LATENT_SIZE}"
        )
    model = build_daep(cfg)
    if not ckpt.get("use_phase", False):
        model = patch_model_no_phase(model)
    model.load_state_dict(ckpt["state_dict"], strict=True)
    return DaepEncoder(model.eval(), tokens, dim)


class DaepReference:
    """One dataset's reference latents, memory-mapped so workers share pages."""

    def __init__(self, server_dir: Path, public_dir: Path):
        latents_path = server_dir / daep_bundle.LATENTS_FILENAME
        index_path = server_dir / daep_bundle.INDEX_FILENAME
        if not latents_path.is_file() or not index_path.is_file():
            raise DatasetUnavailable(
                f"DAEP reference latents not installed: {server_dir}"
            )
        try:
            descriptor = daep_bundle.read_descriptor(
                public_dir / daep_bundle.DESCRIPTOR_FILENAME
            )
        except (OSError, ValueError, daep_bundle.BundleError) as exc:
            raise DatasetUnavailable(
                f"DAEP bundle descriptor unreadable in {public_dir}"
            ) from exc
        with np.load(index_path, allow_pickle=False) as index:
            bundle_id = str(index["bundle_id"])
        if bundle_id != descriptor.get("bundle_id"):
            raise DatasetUnavailable(
                "DAEP reference latents were built from a different bundle than the "
                "one the explorer serves; matching disabled"
            )
        self.latents = np.load(latents_path, mmap_mode="r", allow_pickle=False)

    def twins(self, z: np.ndarray, tokens: int, k: int) -> list[dict[str, Any]]:
        """Rank the reference rows by similarity to one embedded spectrum.

        Args:
            z: The query's latent tokens, shape ``(tokens, dim)``.
            tokens: Number of latent tokens.
            k: How many twins to return.

        Returns:
            Up to ``k`` rows, most similar first, each with its
            ``reference_index`` and ``cosine_similarity`` (the mean per-token
            cosine similarity, which is one minus the explorer's distance).
        """
        query = daep_bundle.normalize_tokens(np.asarray(z)[None])[0]
        distances = daep_bundle.latent_distances(self.latents, query, tokens)
        k = min(int(k), len(distances))
        if k <= 0:
            return []
        nearest = np.argpartition(distances, k - 1)[:k]
        nearest = nearest[np.argsort(distances[nearest], kind="stable")]
        return [
            {"reference_index": int(i), "cosine_similarity": float(1.0 - distances[i])}
            for i in nearest
        ]


class DatasetMatcher:
    """A dataset's encoder paired with its reference latents."""

    def __init__(self, encoder: DaepEncoder, reference: DaepReference):
        self.encoder = encoder
        self.reference = reference

    def encode(
        self, wave: np.ndarray, flux: np.ndarray, valid: np.ndarray
    ) -> np.ndarray:
        """Embed one preprocessed spectrum; see :meth:`DaepEncoder.encode`."""
        return self.encoder.encode(wave, flux, valid)

    def twins(self, z: np.ndarray, k: int = 50) -> list[dict[str, Any]]:
        """Rank reference rows for an embedded spectrum; see :meth:`DaepReference.twins`."""
        return self.reference.twins(z, self.encoder.tokens, k)


@lru_cache(maxsize=None)
def _load_matcher(
    encoder_path: str, server_dir: str, public_dir: str
) -> DatasetMatcher:
    reference = DaepReference(Path(server_dir), Path(public_dir))
    encoder = load_encoder(Path(encoder_path))
    logger.info("Loaded DAEP upload model %s", Path(encoder_path).parent.name)
    return DatasetMatcher(encoder, reference)


_load_lock = Lock()


def matcher_for(dataset_id: str) -> DatasetMatcher:
    """Return the cached matcher for a dataset, loading it on first use.

    Args:
        dataset_id: One of the explorer's dataset ids.

    Returns:
        The dataset's matcher.

    Raises:
        DatasetUnavailable: If the dataset is unknown or its files cannot be used.
    """
    dataset = next((d for d in daep_bundle.TWINS_DATASETS if d.id == dataset_id), None)
    if dataset is None:
        raise DatasetUnavailable(f"Unknown DAEP dataset: {dataset_id}")
    settings = get_settings()
    paths = (
        getattr(settings, dataset.encoder_setting),
        getattr(settings, dataset.server_dir_setting),
        getattr(settings, dataset.dir_setting),
    )
    with _load_lock:
        return _load_matcher(*paths)
