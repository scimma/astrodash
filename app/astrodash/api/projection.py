"""The API's view of a classification: no trust labels, and a calibration status.

The classifiers return what the web UI needs, including ``reliable`` flags
derived from probabilities no model has calibrated, and the DASH network's
1,024-value internal activation that only the twins flow reads. An agent shown
a flag that says reliable beside a probability that is uncalibrated may report
the flag, so the API drops both and says, beside every probability, whether it
is calibrated. The classifiers and the web UI are unchanged.
"""

from __future__ import annotations

from typing import Any

#: Members the API never returns.
DROPPED_KEYS = frozenset({"reliable", "reliable_matches", "embedding"})

CALIBRATED = "calibrated"
UNCALIBRATED = "uncalibrated"

# Which models have a published calibration measurement. None has one yet.
_CALIBRATED_MODELS: frozenset[str] = frozenset()


def calibration_status(model_type: str) -> str:
    """Return whether a model's probabilities are calibrated.

    Args:
        model_type: The model that answered.

    Returns:
        ``calibrated`` for a model with a calibration measurement, otherwise
        ``uncalibrated``.
    """
    return CALIBRATED if model_type in _CALIBRATED_MODELS else UNCALIBRATED


def _project(value: Any, status: str) -> Any:
    if isinstance(value, dict):
        projected = {
            key: _project(item, status)
            for key, item in value.items()
            if key not in DROPPED_KEYS
        }
        if "probability" in projected:
            projected["calibration"] = status
        return projected
    if isinstance(value, list):
        return [_project(item, status) for item in value]
    return value


def project_classification(results: Any, model_type: str) -> dict[str, Any]:
    """Return the API's view of one classification result.

    Args:
        results: The classifier's result, as JSON-safe values.
        model_type: The model that answered.

    Returns:
        The result without ``reliable``, ``reliable_matches`` or
        ``embedding`` at any depth, with ``calibration`` beside every
        ``probability`` and on the classification itself, which also holds
        any ``class_probabilities`` map.
    """
    status = calibration_status(model_type)
    projected = _project(results if isinstance(results, dict) else {}, status)
    projected["calibration"] = status
    return projected
