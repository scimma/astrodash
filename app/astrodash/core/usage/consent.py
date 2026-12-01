"""A visitor's choice about being identified, and the visitor ID it grants.

Every visitor is asked, wherever they are. Until they accept, no identifying
cookie is set and their events carry no identity; not answering counts as
declining. Two first-party cookies hold the outcome:

* the choice cookie says ``accepted`` or ``declined`` and holds no
  identifier, so a decline is remembered without identifying anyone;
* the visitor cookie holds a random ID, signed with the site's secret key,
  that the server sets only in answer to an accept.

Both last 395 days and are not renewed, which recognizes one browser across a
twelve-month reporting period while staying under the 400-day cap browsers
apply. A visitor cookie that does not verify, for example after the secret key
is rotated, counts as no consent and its value is never recorded.

New IDs are capped per worker process per hour. A script repeating the accept
action could otherwise mint enough IDs to exhaust InfluxDB's limit on distinct
values of a tag, which would stop identified recording for every visitor.
"""

import logging
import secrets
import threading
import time
from typing import Any, Callable, Mapping, Optional

from django.core import signing
from django.http import HttpResponse

from astrodash.config.settings import get_settings
from astrodash.infrastructure.usage import USAGE_LOGGER_NAME

logger = logging.getLogger(USAGE_LOGGER_NAME)

CONSENT_COOKIE = "astrodash_usage_consent"
VISITOR_COOKIE = "astrodash_visitor"
VISITOR_SALT = "astrodash.usage.visitor"

ACCEPTED = "accepted"
DECLINED = "declined"
UNANSWERED = "unanswered"

ACTION_ACCEPT = "accept"
ACTION_DECLINE = "decline"
ACTION_WITHDRAW = "withdraw"
ACTIONS = (ACTION_ACCEPT, ACTION_DECLINE, ACTION_WITHDRAW)

COOKIE_MAX_AGE = 395 * 24 * 3600
ISSUE_WINDOW_SECONDS = 3600


class IssueLimiter:
    """Count new visitor IDs in fixed hourly windows for this process."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        """Build the limiter.

        Args:
            clock: Monotonic clock in seconds, injectable for tests.
        """
        self._clock = clock
        self._window_start = clock()
        self._issued = 0
        self._lock = threading.Lock()

    def allow(self, cap: int) -> bool:
        """Take one issue from the current window if any remain.

        Args:
            cap: The most IDs the window may issue.

        Returns:
            True when an ID may be issued.
        """
        with self._lock:
            now = self._clock()
            if now - self._window_start >= ISSUE_WINDOW_SECONDS:
                self._window_start = now
                self._issued = 0
            if self._issued >= cap:
                return False
            self._issued += 1
            return True


_limiter = IssueLimiter()


def _cookies(request: Any) -> Mapping[str, str]:
    return getattr(request, "COOKIES", None) or {}


def _signer() -> signing.Signer:
    return signing.Signer(salt=VISITOR_SALT)


def _unsign(signed: Optional[str]) -> Optional[str]:
    """Return the visitor ID inside a signed cookie value, if it verifies."""
    if not signed:
        return None
    try:
        return _signer().unsign(signed)
    except signing.BadSignature:
        return None


def verified_visitor_id(request: Any) -> Optional[str]:
    """Return the visitor ID of a request that carries an accepted consent.

    Args:
        request: The Django request.

    Returns:
        The visitor ID when the choice cookie says accepted and the visitor
        cookie verifies; otherwise ``None``.
    """
    cookies = _cookies(request)
    if cookies.get(CONSENT_COOKIE) != ACCEPTED:
        return None
    return _unsign(cookies.get(VISITOR_COOKIE))


def consent_state(request: Any) -> str:
    """Return the visitor's choice as the banner and privacy page see it.

    Args:
        request: The Django request.

    Returns:
        :data:`ACCEPTED` only with a verified visitor ID, :data:`DECLINED`
        after a decline or withdrawal, else :data:`UNANSWERED`.
    """
    if verified_visitor_id(request):
        return ACCEPTED
    cookies = _cookies(request)
    if cookies.get(CONSENT_COOKIE) == DECLINED:
        return DECLINED
    return UNANSWERED


def _set_cookie(response: HttpResponse, name: str, value: str) -> None:
    response.set_cookie(
        name,
        value,
        max_age=COOKIE_MAX_AGE,
        secure=True,
        httponly=True,
        samesite="Lax",
    )


def apply_choice(request: Any, action: str, response: HttpResponse) -> bool:
    """Set or clear the consent cookies on a response for one choice.

    Accepting issues a new ID only when the request has no valid one, and only
    under the hourly cap; over the cap no cookie is set, so the choice stays
    open and the banner stays in place. Declining and withdrawing delete the
    visitor cookie and remember the decline.

    Args:
        request: The request carrying the choice.
        action: One of :data:`ACTIONS`.
        response: The response to set cookies on.

    Returns:
        False when an accept was refused because the cap is reached, so no
        cookie was set; True otherwise.
    """
    if action != ACTION_ACCEPT:
        response.delete_cookie(VISITOR_COOKIE, samesite="Lax")
        _set_cookie(response, CONSENT_COOKIE, DECLINED)
        return True
    if _unsign(_cookies(request).get(VISITOR_COOKIE)) is None:
        if not _limiter.allow(get_settings().usage_visitor_id_cap_per_hour):
            logger.warning(
                "Visitor ID not issued: the hourly cap for this process is reached"
            )
            return False
        _set_cookie(response, VISITOR_COOKIE, _signer().sign(secrets.token_hex(16)))
    _set_cookie(response, CONSENT_COOKIE, ACCEPTED)
    return True
