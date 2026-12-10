"""Transient uploaded-spectrum inference against validated DAEP reference bundles."""

from __future__ import annotations
import logging
from pathlib import Path
import numpy as np
from astrodash.upload_preflight import _parse_ascii, _parse_fits, inspect_spectrum
from astrodash.twins_upload_limits import UploadLimits, read_uploads
from astrodash.daep_upload_metadata import detect, _units, suggested_wavelength_unit
from astrodash.daep_inference import DatasetUnavailable, matcher_for
from astrodash.infrastructure.explorer.daep_bundle import (
    TWINS_DATASETS_BY_ID as DATASETS,
)

logger = logging.getLogger(__name__)


def preview(files, limits=None):
    rows = []
    for idx, (name, raw) in enumerate(
        read_uploads(files, limits or UploadLimits.from_settings())
    ):
        check = inspect_spectrum(name, raw)
        row = {
            "index": idx,
            "filename": name,
            "status": check.status,
            "reason": check.reason,
            "n_samples": check.n_samples,
            "wavelength_min": check.wavelength_min,
            "wavelength_max": check.wavelength_max,
        }
        if check.status == "parsed":
            try:
                meta = detect(name, raw)
                if meta["wavelength_unit"] is None:
                    meta["wavelength_unit"] = suggested_wavelength_unit(
                        check.wavelength_min, check.wavelength_max
                    )
                    if meta["wavelength_unit"] is None:
                        meta["wavelength_unit"] = "angstrom"
                        meta["wavelength_unit_source"] = "assumed"
                    else:
                        meta["wavelength_unit_source"] = "suggested"
                row.update(meta)
            except Exception as exc:
                row.update(
                    status="rejected",
                    reason="Metadata parsing failed: " + str(exc)[:250],
                )
        rows.append(row)
    return rows


def _values(filename, raw, mode, metadata, override):
    check = inspect_spectrum(filename, raw)
    if check.status != "parsed":
        raise ValueError(check.reason)
    found = detect(filename, raw)
    if mode not in DATASETS:
        raise ValueError("Unsupported DAEP mode")
    # Multi-object training uses the rest-frame wavelength convention.
    frame = "observer" if mode == "observer_frame" else "rest"
    if found.get("input_frame") and found["input_frame"] != frame:
        found.setdefault("warnings", []).append(
            "File frame metadata differs from selected model; wavelengths were left unchanged."
        )
    found["input_frame"] = frame
    # The original reference models are already in their corresponding frames.
    # Never silently deredshift, MW-correct, or convert air/vacuum here.
    ext = Path(filename).suffix.lower()
    wave, flux = (
        _parse_fits(raw) if ext in {".fits", ".fit", ".fts"} else _parse_ascii(raw, ext)
    )
    from astrodash.daep_upload_preprocess import prepare

    w, v, mask = prepare(
        wave,
        flux,
        redshift=None,
        deredshift=False,
        input_frame=frame,
        wavelength_medium="air",
        wavelength_unit=found["wavelength_unit"],
        flux_unit=found["flux_unit"],
        mask_telluric=False,
    )
    return found, w, v, mask, None, "not_applied"


def run_uploads(files, *, mode, overrides=None, limits=None):
    if mode not in DATASETS:
        raise ValueError("Unknown DAEP model")
    overrides = overrides or {}
    try:
        model = matcher_for(mode)
    except DatasetUnavailable as exc:
        logger.warning("Uploaded-spectrum search unavailable for %s: %s", mode, exc)
        raise
    items = list(read_uploads(files, limits or UploadLimits.from_settings()))
    output = []
    for idx, (filename, raw) in enumerate(items):
        row = {"index": idx, "filename": filename, "status": "rejected"}
        try:
            found, w, values, mask, ebv, mw_source = _values(
                filename, raw, mode, None, overrides.get(str(idx))
            )
            z = model.encode(w, values, mask)
            twins = model.twins(z, k=50)
            row.update(
                status="matched",
                reason="",
                object_name=found["object_name"],
                flux=values.tolist(),
                mask=mask.astype(int).tolist(),
                twins=twins,
                redshift=found["redshift"],
                input_frame=found["input_frame"],
                mw_ebv=ebv,
                mw_ebv_source=mw_source,
                warnings=found["warnings"],
            )
        except Exception as exc:
            row["reason"] = str(exc)[:450]
        output.append(row)
    return output
