"""Find the country and network owner of an address from local lookup files.

The files are the DB-IP Lite Country and ASN databases in MaxMind DB format,
delivered to the data volume with the other data files. Their licence (CC BY
4.0) requires attribution, which the privacy page carries. Each file is opened
once per process on first use. A missing or unreadable file, a local
address, or an address the files do not know all yield empty values, so a
lookup never fails the request that asked for it.
"""

import ipaddress
import os
import threading
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

import maxminddb


@dataclass(frozen=True)
class NetworkInfo:
    """What the lookup files say about an address.

    Attributes:
        country: ISO 3166-1 alpha-2 country code, or empty.
        owner: Name of the organization that announces the network, or empty.
    """

    country: str = ""
    owner: str = ""


EMPTY = NetworkInfo()

# Networks that never identify a visitor's organization: private and shared
# address space, loopback, link-local and multicast. Checked explicitly rather
# than with ``is_global``, which would also reject the documentation ranges.
_LOCAL_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "224.0.0.0/4",
        "::/128",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
        "ff00::/8",
    )
)

# A sentinel for a file that could not be opened, so it is not retried on
# every request.
_UNAVAILABLE = object()


def lookup_files_present(country_path: str, asn_path: str) -> bool:
    """Report whether both lookup files exist.

    Args:
        country_path: Path of the country database.
        asn_path: Path of the ASN database.

    Returns:
        True when both paths are regular files.
    """
    return os.path.isfile(country_path) and os.path.isfile(asn_path)


class NetworkLookup:
    """Look addresses up in the country and ASN databases."""

    def __init__(
        self,
        country_path: str,
        asn_path: str,
        opener: Callable[[str], Any] = maxminddb.open_database,
    ) -> None:
        """Build the lookup; nothing is opened until the first lookup.

        Args:
            country_path: Path of the country database.
            asn_path: Path of the ASN database.
            opener: Opens one database file; injectable for tests.
        """
        self._paths = {"country": country_path, "asn": asn_path}
        self._opener = opener
        self._readers: Dict[str, Any] = {}
        self._lock = threading.Lock()

    def _reader(self, name: str) -> Optional[Any]:
        with self._lock:
            if name not in self._readers:
                try:
                    self._readers[name] = self._opener(self._paths[name])
                except Exception:  # absent or unreadable: degrade to empty
                    self._readers[name] = _UNAVAILABLE
            reader = self._readers[name]
        return None if reader is _UNAVAILABLE else reader

    def _record(self, name: str, address: str) -> Dict[str, Any]:
        reader = self._reader(name)
        if reader is None:
            return {}
        try:
            record = reader.get(address)
        except Exception:
            return {}
        return record if isinstance(record, dict) else {}

    def lookup(self, address: str) -> NetworkInfo:
        """Find the country and network owner of one address.

        Args:
            address: An IPv4 or IPv6 address as text.

        Returns:
            The country code and owner name, each empty when unknown. A
            malformed or local address returns :data:`EMPTY`.
        """
        try:
            parsed = ipaddress.ip_address(address)
        except ValueError:
            return EMPTY
        if any(parsed in network for network in _LOCAL_NETWORKS):
            return EMPTY
        text = str(parsed)
        country = (self._record("country", text).get("country") or {}).get("iso_code")
        owner = self._record("asn", text).get("autonomous_system_organization")
        return NetworkInfo(
            country=country if isinstance(country, str) else "",
            owner=owner if isinstance(owner, str) else "",
        )
