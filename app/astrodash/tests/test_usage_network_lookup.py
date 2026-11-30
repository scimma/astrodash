"""A request's country and network owner are found from local lookup files.

Addresses here come from the ranges reserved for documentation (RFC 5737 and
RFC 3849), never from a real visitor.
"""

import os
import tempfile
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from astrodash.core.usage.client_address import client_address
from astrodash.infrastructure.usage import USAGE_LOGGER_NAME
from astrodash.infrastructure.usage.network_lookup import (
    EMPTY,
    NetworkInfo,
    NetworkLookup,
    lookup_files_present,
)

PUBLIC_V4 = "203.0.113.7"
PUBLIC_V6 = "2001:db8::7"


def request_with(remote_addr="192.0.2.10", forwarded=None):
    meta = {"REMOTE_ADDR": remote_addr}
    if forwarded is not None:
        meta["HTTP_X_FORWARDED_FOR"] = forwarded
    return SimpleNamespace(META=meta)


class ClientAddressTests(SimpleTestCase):
    def test_two_forwarded_entries_return_the_one_the_proxy_saw(self):
        request = request_with(forwarded="198.51.100.1, 203.0.113.7")
        self.assertEqual(client_address(request), "203.0.113.7")

    def test_one_forwarded_entry_is_returned(self):
        self.assertEqual(
            client_address(request_with(forwarded="203.0.113.7")), "203.0.113.7"
        )

    def test_no_forwarded_header_returns_the_socket_address(self):
        self.assertEqual(client_address(request_with()), "192.0.2.10")

    def test_blank_forwarded_header_falls_back_to_the_socket(self):
        self.assertEqual(client_address(request_with(forwarded=" , ")), "192.0.2.10")


class FakeReader:
    def __init__(self, records):
        self.records = records

    def get(self, address):
        return self.records.get(address)


def fake_opener(tables):
    """Open a fake reader by path, as maxminddb.open_database would."""

    def open_database(path):
        if path not in tables:
            raise FileNotFoundError(path)
        return FakeReader(tables[path])

    return open_database


COUNTRY = {
    PUBLIC_V4: {"country": {"iso_code": "US"}},
    PUBLIC_V6: {"country": {"iso_code": "DE"}},
}
ASN = {
    PUBLIC_V4: {"autonomous_system_organization": "Example University"},
    PUBLIC_V6: {"autonomous_system_organization": "Beispiel Institut"},
}


class NetworkLookupTests(SimpleTestCase):
    def lookup(self, tables=None):
        tables = {"/c.mmdb": COUNTRY, "/a.mmdb": ASN} if tables is None else tables
        return NetworkLookup("/c.mmdb", "/a.mmdb", opener=fake_opener(tables))

    def test_known_address_returns_country_and_owner(self):
        self.assertEqual(
            self.lookup().lookup(PUBLIC_V4), NetworkInfo("US", "Example University")
        )
        self.assertEqual(
            self.lookup().lookup(PUBLIC_V6), NetworkInfo("DE", "Beispiel Institut")
        )

    def test_a_miss_returns_empty_values(self):
        self.assertEqual(self.lookup().lookup("198.51.100.99"), EMPTY)

    def test_private_and_loopback_addresses_are_not_looked_up(self):
        for address in ("10.0.0.5", "192.168.1.1", "127.0.0.1", "::1"):
            with self.subTest(address=address):
                self.assertEqual(self.lookup().lookup(address), EMPTY)

    def test_malformed_address_returns_empty_values_without_raising(self):
        for address in ("", "not-an-ip", "203.0.113.7:443", "999.1.1.1"):
            with self.subTest(address=address):
                self.assertEqual(self.lookup().lookup(address), EMPTY)

    def test_absent_files_give_empty_values_on_every_call_without_logging(self):
        lookup = self.lookup(tables={})
        with self.assertNoLogs(USAGE_LOGGER_NAME, level="WARNING"):
            for _ in range(3):
                self.assertEqual(lookup.lookup(PUBLIC_V4), EMPTY)

    def test_files_are_opened_once_per_process(self):
        calls = []
        opener = fake_opener({"/c.mmdb": COUNTRY, "/a.mmdb": ASN})

        def counting(path):
            calls.append(path)
            return opener(path)

        lookup = NetworkLookup("/c.mmdb", "/a.mmdb", opener=counting)
        lookup.lookup(PUBLIC_V4)
        lookup.lookup(PUBLIC_V6)
        self.assertEqual(sorted(calls), ["/a.mmdb", "/c.mmdb"])

    def test_one_file_missing_still_answers_from_the_other(self):
        lookup = self.lookup(tables={"/c.mmdb": COUNTRY})
        self.assertEqual(lookup.lookup(PUBLIC_V4), NetworkInfo("US", ""))

    def test_a_reader_error_returns_empty_values(self):
        class Broken:
            def get(self, address):
                raise ValueError("corrupt database")

        lookup = NetworkLookup("/c", "/a", opener=lambda path: Broken())
        self.assertEqual(lookup.lookup(PUBLIC_V4), EMPTY)


class LookupFilesPresentTests(SimpleTestCase):
    def test_both_present(self):
        with tempfile.NamedTemporaryFile() as c, tempfile.NamedTemporaryFile() as a:
            self.assertTrue(lookup_files_present(c.name, a.name))

    def test_one_absent(self):
        with tempfile.NamedTemporaryFile() as c:
            self.assertFalse(lookup_files_present(c.name, "/nonexistent/asn.mmdb"))


class MaxmindPackageTests(SimpleTestCase):
    def test_the_reader_package_imports(self):
        import maxminddb

        self.assertTrue(callable(maxminddb.open_database))


class StartupLookupLineTests(SimpleTestCase):
    def test_recording_on_without_lookup_files_warns_once(self):
        from django.apps import apps

        from astrodash.tests.usage_fixtures import FULL_ENV

        env = dict(
            FULL_ENV,
            ASTRODASH_USAGE_COUNTRY_DB_PATH="/nonexistent/country.mmdb",
            ASTRODASH_USAGE_ASN_DB_PATH="/nonexistent/asn.mmdb",
        )
        from astrodash.core.usage import events

        no_policies = mock.Mock(retention_policies=mock.Mock(return_value=[]))
        with mock.patch.dict(os.environ, env, clear=False), mock.patch.object(
            events, "client_for", return_value=no_policies
        ), self.assertLogs(USAGE_LOGGER_NAME, level="INFO") as logs:
            apps.get_app_config("astrodash").ready()
        lookup = [line for line in logs.output if "network lookup" in line]
        self.assertEqual(len(lookup), 1)
        self.assertIn("Usage recording is on", lookup[0])
        self.assertIn("network lookup files missing", lookup[0])
        self.assertTrue(lookup[0].startswith("WARNING"))
