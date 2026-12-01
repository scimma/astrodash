"""Where the reviewed literature catalog lives and where the site serves it."""

from pathlib import Path

# The explorer serves the catalog from the data volume under the twins bundle
# prefix; see astrodash/middleware.py.
CATALOG_URL_PATH = "/astrodash/twins-data/literature/literature_phases.json"


def default_catalog() -> Path:
    """Return the installed catalog's path from the application settings."""
    from astrodash.config.settings import get_settings

    return Path(get_settings().daep_twins_literature_dir) / "literature_phases.json"
