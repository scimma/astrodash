"""Check that the configured retention days match what InfluxDB keeps.

AstroDash never deletes usage events; the retention policy on the InfluxDB
database does. ``ASTRODASH_USAGE_RETENTION_DAYS`` describes that policy so the
privacy notice can state it. If the two drift apart, the notice states the
wrong period, so startup compares them and warns on any difference.

The check is one bounded read. Any failure is a warning; it never stops the
process and never turns recording off.
"""

import logging
from typing import Optional, Protocol, Sequence, Tuple

from astrodash.infrastructure.usage.influx_client import (
    InfluxQueryError,
    RetentionPolicy,
)

RETENTION_DAYS_VAR = "ASTRODASH_USAGE_RETENTION_DAYS"
SECONDS_PER_DAY = 86400


class PolicyReader(Protocol):
    """Anything that can list the database's retention policies."""

    def retention_policies(self) -> Sequence[RetentionPolicy]:
        """Return the database's retention policies."""


def _policy_in_use(
    policies: Sequence[RetentionPolicy], configured: Optional[str]
) -> Optional[RetentionPolicy]:
    for policy in policies:
        if (configured and policy.name == configured) or (
            not configured and policy.default
        ):
            return policy
    return None


def check_retention(
    reader: PolicyReader, configured_policy: Optional[str], retention_days: int
) -> Tuple[int, str]:
    """Compare the policy events are written under with the configured days.

    Args:
        reader: Lists the database's retention policies.
        configured_policy: The policy writes name, or ``None`` for the
            database default.
        retention_days: The configured retention, in days.

    Returns:
        A log level and a line: INFO when they match, WARNING when they
        differ or the check could not be made. The line names the policy
        and the variable, never a credential.
    """
    try:
        policies = reader.retention_policies()
    except InfluxQueryError as exc:
        return logging.WARNING, f"Usage retention could not be checked: {exc}"
    policy = _policy_in_use(policies, configured_policy)
    if policy is None:
        wanted = (
            f"policy {configured_policy}" if configured_policy else "default policy"
        )
        return (
            logging.WARNING,
            f"Usage retention could not be checked: no {wanted} on the database",
        )
    if policy.seconds is None:
        return (
            logging.WARNING,
            f"Usage retention could not be checked: the duration of policy "
            f"{policy.name} could not be read",
        )
    if policy.seconds == 0:
        return (
            logging.WARNING,
            f"Usage retention mismatch: policy {policy.name} keeps events "
            f"forever, but {RETENTION_DAYS_VAR} is {retention_days}, which the "
            f"privacy notice states",
        )
    if policy.seconds != retention_days * SECONDS_PER_DAY:
        kept = policy.seconds / SECONDS_PER_DAY
        return (
            logging.WARNING,
            f"Usage retention mismatch: policy {policy.name} keeps events "
            f"{kept:g} days, but {RETENTION_DAYS_VAR} is {retention_days}, which "
            f"the privacy notice states",
        )
    return (
        logging.INFO,
        f"Usage retention: policy {policy.name} keeps events {retention_days} "
        f"days, matching {RETENTION_DAYS_VAR}",
    )
