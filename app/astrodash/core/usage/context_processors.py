"""Give every template the visitor's choice about usage identification."""

from typing import Any, Dict, Union

from astrodash.core.usage.consent import consent_state
from astrodash.core.usage.events import recording_enabled


def usage_consent(request: Any) -> Dict[str, Union[bool, str]]:
    """Expose the consent state and whether usage is recorded to templates.

    Args:
        request: The Django request.

    Returns:
        ``usage_consent_state``: ``"unanswered"``, ``"accepted"`` or
        ``"declined"``. ``usage_recording``: whether this process records
        usage. The banner shows only while recording is on and the state is
        unanswered, so a deployment with recording off asks nothing.
    """
    return {
        "usage_consent_state": consent_state(request),
        "usage_recording": recording_enabled(),
    }
