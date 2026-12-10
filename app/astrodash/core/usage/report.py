"""Turn a period's usage events into the figures of the funding report.

The report fills this paragraph:

    In the reporting year AstroDash served ___ classifications to an
    estimated ___ distinct researchers at ___ institutions in ___ countries.
    Of those classifications, ___ % were from the DASH model, ... The
    researchers classified ___ supernovae by name from WISeREP and ___
    uploaded spectra. ___ estimated distinct researchers at ___ institutions
    in ___ countries used the Spectral Twins explorer to explore ___ unique
    supernovae.

Counts of classifications, supernovae and uploaded spectra cover every
consent state. Researcher, institution and country figures come from
identified events only, so they are reported with the share of events that
carry an identity. A researcher is a consenting browser, so that figure is an
estimate; institutions and countries are lower bounds. Which network owners
are research institutions is judged by a person at report time, so the
figures list the owners rather than count institutions.
"""

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Mapping, Optional, Set

from astrodash.core.usage.events import (
    EVENT_CLASSIFICATION,
    EVENT_TWINS_SEARCH,
    EVENT_TWINS_SELECTION,
    EVENT_TWINS_UPLOAD,
    SOURCE_BY_NAME,
    SOURCE_UPLOAD,
)
from astrodash.infrastructure.wiserep.selection import normalize_designation

_TWINS_EVENTS = (EVENT_TWINS_SELECTION, EVENT_TWINS_SEARCH, EVENT_TWINS_UPLOAD)


@dataclass
class Figures:
    """Every figure the report paragraph needs, for one environment.

    Attributes:
        classifications: Successful classifications, all consent states.
        researchers: Distinct consenting browsers that classified.
        countries: Distinct countries of those browsers.
        classification_owners: Network owner to distinct classifying visitors.
        model_shares: Model ID to its percentage of classifications.
        by_name_supernovae: Distinct objects classified by name.
        uploaded_spectra: Classifications of an uploaded spectrum.
        twins_researchers: Distinct consenting browsers that used the
            explorer: at least one selection, FIND TWINS search or search with
            uploaded spectra.
        twins_countries: Distinct countries of those browsers.
        twins_owners: Network owner to distinct twins-using visitors.
        unique_supernovae_explored: Distinct objects named by selections and
            by-name searches, all consent states.
        upload_searches: Explorer searches with uploaded spectra.
        upload_spectra: Spectra those searches held.
        identified_share: Percentage of all events that carry an identity.
        events_per_visitor: Visitor ID to its number of events, so that a
            burst from one ID stands out.
    """

    classifications: int = 0
    researchers: int = 0
    countries: int = 0
    classification_owners: Dict[str, int] = field(default_factory=dict)
    model_shares: Dict[str, float] = field(default_factory=dict)
    by_name_supernovae: int = 0
    uploaded_spectra: int = 0
    twins_researchers: int = 0
    twins_countries: int = 0
    twins_owners: Dict[str, int] = field(default_factory=dict)
    unique_supernovae_explored: int = 0
    upload_searches: int = 0
    upload_spectra: int = 0
    identified_share: float = 0.0
    events_per_visitor: Dict[str, int] = field(default_factory=dict)


def _percent(part: int, whole: int) -> float:
    return round(100.0 * part / whole, 1) if whole else 0.0


def _object_key(name: Optional[str]) -> str:
    return normalize_designation(name) if isinstance(name, str) else ""


def _owners(rows: Iterable[Mapping[str, Any]]) -> Dict[str, int]:
    """Count distinct visitors per network owner."""
    visitors: Dict[str, Set[str]] = {}
    for row in rows:
        owner = row.get("network_owner")
        if row.get("visitor") and owner:
            visitors.setdefault(owner, set()).add(row["visitor"])
    return {owner: len(ids) for owner, ids in sorted(visitors.items())}


def compute_figures(rows: Iterable[Mapping[str, Any]], environment: str) -> Figures:
    """Compute the report figures from event rows.

    Args:
        rows: Events as read from InfluxDB, one mapping per event, keyed by
            tag and field name.
        environment: Only rows tagged with this environment are counted.

    Returns:
        The figures. An empty period gives all zeroes.
    """
    rows = [row for row in rows if row.get("environment") == environment]
    classified = [row for row in rows if row.get("event") == EVENT_CLASSIFICATION]
    twins = [row for row in rows if row.get("event") in _TWINS_EVENTS]
    identified = [row for row in rows if row.get("visitor")]
    identified_classified = [row for row in classified if row.get("visitor")]
    identified_twins = [row for row in twins if row.get("visitor")]

    models = Counter(row.get("model_id") or "unknown" for row in classified)
    by_name = {
        _object_key(row.get("designation") or row.get("object_name"))
        for row in classified
        if row.get("source") == SOURCE_BY_NAME
    }
    explored = {_object_key(row.get("designation")) for row in twins}
    uploads = [row for row in rows if row.get("event") == EVENT_TWINS_UPLOAD]

    return Figures(
        classifications=len(classified),
        researchers=len({row["visitor"] for row in identified_classified}),
        countries=len(
            {row["country"] for row in identified_classified if row.get("country")}
        ),
        classification_owners=_owners(identified_classified),
        model_shares={
            model: _percent(count, len(classified))
            for model, count in models.most_common()
        },
        by_name_supernovae=len(by_name - {""}),
        uploaded_spectra=sum(
            1 for row in classified if row.get("source") == SOURCE_UPLOAD
        ),
        twins_researchers=len({row["visitor"] for row in identified_twins}),
        twins_countries=len(
            {row["country"] for row in identified_twins if row.get("country")}
        ),
        twins_owners=_owners(identified_twins),
        unique_supernovae_explored=len(explored - {""}),
        upload_searches=len(uploads),
        upload_spectra=sum(int(row.get("spectra") or 0) for row in uploads),
        identified_share=_percent(len(identified), len(rows)),
        events_per_visitor=dict(
            sorted(Counter(row["visitor"] for row in identified).items())
        ),
    )
