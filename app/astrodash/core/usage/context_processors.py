"""Give every template the visitor's choice about usage identification."""

from typing import Any, Dict

from astrodash.core.usage.consent import consent_state


def usage_consent(request: Any) -> Dict[str, str]:
    """Expose the consent state to templates.

    Args:
        request: The Django request.

    Returns:
        ``usage_consent_state``: ``"unanswered"``, ``"accepted"`` or
        ``"declined"``. The banner shows while it is unanswered.
    """
    return {"usage_consent_state": consent_state(request)}
