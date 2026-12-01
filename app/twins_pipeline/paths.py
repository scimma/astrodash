"""Where the reviewed literature catalog lives and where the site serves it."""

from pathlib import Path

from astrodash.infrastructure.explorer.daep_bundle import (
    LITERATURE_FILENAME,
    LITERATURE_URL_SUFFIX,
)
from astrodash.middleware import TWINS_BUNDLE_URL_PREFIX

CATALOG_URL_PATH = TWINS_BUNDLE_URL_PREFIX + LITERATURE_URL_SUFFIX + LITERATURE_FILENAME


def default_catalog() -> Path:
    """Return the installed catalog's path from the application settings."""
    from astrodash.config.settings import get_settings

    return Path(get_settings().daep_twins_literature_dir) / LITERATURE_FILENAME
