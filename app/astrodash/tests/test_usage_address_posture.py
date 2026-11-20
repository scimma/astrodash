"""Production source may read the visitor's network address in one place only.

Usage recording turns an address into a country and a network owner and then
forgets it; the address itself must never be stored, logged or sent outside
the cluster. Keeping every read of it behind one function makes that
reviewable, so this guard fails the suite when any other production module
reads the socket address or a forwarding header.

Two modules are exempt by path: the one address function, and the unused
``core/middleware.py``, which reads forwarding headers for rate limiting and
is not wired into any middleware list.
"""

import re
import tempfile
from pathlib import Path
from typing import List, Tuple

from django.test import SimpleTestCase

APP_ROOT = Path(__file__).resolve().parent.parent.parent
EXCLUDED_DIR_NAMES = {"tests", "migrations", "__pycache__"}
EXEMPT_MODULES = {
    Path("astrodash") / "core" / "usage" / "client_address.py",
    Path("astrodash") / "core" / "middleware.py",
}

# The socket address and the forwarding headers, in META or header spelling.
ADDRESS_READ_PATTERN = re.compile(
    r"REMOTE_ADDR|X[-_]FORWARDED[-_]FOR|X[-_]REAL[-_]IP",
    re.IGNORECASE,
)


def _scan(root: Path) -> List[Tuple[str, int, str]]:
    hits = []
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root)
        if EXCLUDED_DIR_NAMES.intersection(relative.parts):
            continue
        if relative in EXEMPT_MODULES:
            continue
        for number, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
            if ADDRESS_READ_PATTERN.search(line):
                hits.append((str(relative), number, line.strip()))
    return hits


class AddressPostureTests(SimpleTestCase):
    def test_no_other_production_module_reads_the_address(self):
        hits = _scan(APP_ROOT)
        self.assertEqual(
            hits,
            [],
            "Read the visitor's address only through "
            "astrodash.core.usage.client_address.client_address: "
            + "; ".join(f"{p}:{n}: {line}" for p, n, line in hits),
        )


class ExemptMiddlewareTests(SimpleTestCase):
    def test_the_exempt_middleware_module_is_not_wired_in(self):
        """Its exemption holds only while nothing runs it."""
        from django.conf import settings

        self.assertFalse(
            [
                name
                for name in settings.MIDDLEWARE
                if name.startswith("astrodash.core.middleware")
            ],
            "astrodash.core.middleware reads and logs the visitor's address; "
            "route it through client_address before wiring it in",
        )


class GuardPatternsTests(SimpleTestCase):
    def _hits_for(self, source: str) -> List[Tuple[str, int, str]]:
        with tempfile.TemporaryDirectory() as tmp:
            module = Path(tmp) / "astrodash" / "views_probe.py"
            module.parent.mkdir(parents=True)
            module.write_text(source)
            return _scan(Path(tmp))

    def test_socket_address_read_is_caught(self):
        self.assertTrue(self._hits_for('ip = request.META["REMOTE_ADDR"]\n'))

    def test_forwarding_header_read_is_caught(self):
        self.assertTrue(self._hits_for('h = request.headers.get("X-Forwarded-For")\n'))
        self.assertTrue(
            self._hits_for('h = request.META.get("HTTP_X_FORWARDED_FOR")\n')
        )
        self.assertTrue(self._hits_for('h = request.META.get("HTTP_X_REAL_IP")\n'))

    def test_exempt_module_is_not_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            module = Path(tmp) / "astrodash" / "core" / "usage" / "client_address.py"
            module.parent.mkdir(parents=True)
            module.write_text('ip = request.META["REMOTE_ADDR"]\n')
            self.assertEqual(_scan(Path(tmp)), [])

    def test_forwarded_proto_setting_is_not_an_address_read(self):
        self.assertEqual(
            self._hits_for(
                "SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')\n"
            ),
            [],
        )
