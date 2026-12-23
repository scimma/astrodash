"""Helpers for driving the REST API's reopened classification routes in tests."""

import os
import uuid
from unittest import mock

from django.test import override_settings

#: A signing key that is not the committed placeholder, so the switch can open.
REAL_SECRET_KEY = "test-signing-key-not-the-committed-placeholder"


def fresh_caches() -> dict:
    """In-memory caches with no state shared with any other test."""
    run = uuid.uuid4().hex
    return {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": f"api-tests-{run}",
        },
        "upload_copies": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": f"api-tests-copies-{run}",
        },
    }


class _ClassificationOpen:
    """Switch API classification on, with a real signing key and fresh caches.

    The caches are in memory and new for each use, so the rate limiter and the
    concurrency slots start empty. Usable as a context manager or, like a
    ``mock.patch`` patcher, with ``start()`` and ``stop()``.
    """

    def __init__(self) -> None:
        self._env = mock.patch.dict(
            os.environ, {"ASTRODASH_API_CLASSIFICATION_ENABLED": "true"}
        )
        self._key = override_settings(SECRET_KEY=REAL_SECRET_KEY, CACHES=fresh_caches())

    def start(self) -> None:
        self._env.start()
        self._key.enable()

    def stop(self) -> None:
        self._key.disable()
        self._env.stop()

    def __enter__(self) -> "_ClassificationOpen":
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()


def classification_open() -> _ClassificationOpen:
    """Return a switch-opener for a block or a patcher list."""
    return _ClassificationOpen()


class ClassifyServices:
    """Stand-in services for the classify view, so it runs without models.

    Attributes:
        spectrum: The spectrum service mock.
        processing: The processing service mock.
        classification: The classification service mock.
    """

    def __init__(self, results: dict | None = None, model_type: str = "dash") -> None:
        processed = mock.MagicMock()
        processed.x = [4000.0, 6000.0, 9000.0]
        processed.y = [1.0, 2.0, 1.0]
        processed.redshift = 0.0
        outcome = mock.MagicMock()
        outcome.model_type = model_type
        outcome.results = results if results is not None else {"best_matches": []}
        self.spectrum = mock.MagicMock(
            get_spectrum_data=mock.AsyncMock(return_value=mock.MagicMock())
        )
        self.processing = mock.MagicMock(
            process_spectrum_with_params=mock.AsyncMock(return_value=processed)
        )
        self.classification = mock.MagicMock(
            classify_spectrum=mock.AsyncMock(return_value=outcome)
        )
        self._patchers = [
            mock.patch(
                "astrodash.views.get_spectrum_service", return_value=self.spectrum
            ),
            mock.patch(
                "astrodash.views.get_spectrum_processing_service",
                return_value=self.processing,
            ),
            mock.patch(
                "astrodash.views.get_classification_service",
                return_value=self.classification,
            ),
        ]

    def __enter__(self) -> "ClassifyServices":
        for patcher in self._patchers:
            patcher.start()
        return self

    def __exit__(self, *exc: object) -> None:
        for patcher in reversed(self._patchers):
            patcher.stop()
