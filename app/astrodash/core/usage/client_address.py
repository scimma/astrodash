"""The one place production code reads a request's network address.

It has two uses. Usage recording turns the address into a country and a
network owner, using lookup files held locally, and then forgets it. The REST
API's rate limiter turns it into a keyed hash, which counts the caller's
requests for one minute and is then dropped. The address itself is never
written to InfluxDB, to a log or to any other store, and never leaves the
cluster. Keeping every read behind this function makes that reviewable;
``tests/test_usage_address_posture.py`` fails the suite if another production
module reads the address.

The clusters run Traefik on host ports in front of the app server, which
appends the address it saw to ``X-Forwarded-For``. Entries to its left were
supplied by the client and can be forged, so the right-most entry is the one
to trust. Without the header, the socket address is used.
"""

from typing import Any


def client_address(request: Any) -> str:
    """Return the network address the ingress proxy saw for a request.

    Call this only for a request whose visitor has accepted identification,
    or to key the API rate limiter's hash of the caller.

    Args:
        request: The Django request.

    Returns:
        The right-most ``X-Forwarded-For`` entry, else the socket address, or
        an empty string when neither is present.
    """
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    entries = [entry.strip() for entry in forwarded.split(",") if entry.strip()]
    if entries:
        return entries[-1]
    return request.META.get("REMOTE_ADDR", "")
