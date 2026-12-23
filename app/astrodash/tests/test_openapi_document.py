"""The OpenAPI document each deployment serves is true for that deployment.

The document ships in the app image (``astrodash/api/openapi.json``), so these
checks run in CI rather than skipping where the repository's ``docs/`` tree is
absent.
"""

import json
import os
import re
from unittest import mock

import jsonschema
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from django.urls import URLPattern, URLResolver, get_resolver, reverse
from openapi_spec_validator import validate

from astrodash.api import contract, guard
from astrodash.core.exceptions import AmbiguousDesignationException
from astrodash.infrastructure.ml import model_registry
from astrodash.tests.api_fixtures import (
    ClassifyServices,
    classification_open,
    fresh_caches,
)

DOCUMENT = reverse("astrodash_api:openapi")
API_PREFIX = "/astrodash/api/v1"
CLASSIFY = reverse("astrodash_api:process_spectrum")
#: Every status POST /process can answer with, each of which must be documented.
PROCESS_STATUSES = (
    "200",
    "400",
    "403",
    "404",
    "405",
    "409",
    "411",
    "413",
    "422",
    "429",
    "500",
    "502",
    "503",
)
AMBIGUOUS_OBJECT_KEYS = {"designation", "object_type", "redshift"}


def api_route_paths() -> set[str]:
    """The API's routes, in OpenAPI path spelling, without the catch-all."""
    resolver = get_resolver()
    api = next(
        entry
        for entry in resolver.url_patterns
        if isinstance(entry, URLResolver) and entry.namespace == "astrodash_api"
    )
    paths = set()
    for pattern in api.url_patterns:
        if not isinstance(pattern, URLPattern) or pattern.name == "not_found":
            continue
        route = str(pattern.pattern)
        paths.add("/" + re.sub(r"<(?:\w+:)?(\w+)>", r"{\1}", route))
    return paths


@override_settings(CACHES=fresh_caches())
class ServedDocumentTests(SimpleTestCase):
    def document(self, **extra):
        response = self.client.get(DOCUMENT, **extra)
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_the_served_document_validates_as_openapi_3_1(self):
        document = self.document()
        self.assertEqual(document["openapi"], "3.1.0")
        validate(document)

    def test_every_route_has_a_path_and_every_path_has_a_route(self):
        self.assertEqual(set(self.document()["paths"]), api_route_paths())

    def test_the_only_server_is_the_origin_the_request_came_to(self):
        document = self.document(HTTP_HOST="astrodash-dev.example.org")
        self.assertEqual(
            document["servers"],
            [
                {
                    "url": f"http://astrodash-dev.example.org{API_PREFIX}",
                    "description": "This deployment",
                }
            ],
        )

    def test_the_version_is_the_running_one(self):
        with override_settings(APP_VERSION="v9.9.9-test"):
            self.assertEqual(self.document()["info"]["version"], "v9.9.9-test")

    def test_the_limits_equal_the_settings_and_follow_them(self):
        limits = self.document()["info"]["x-limits"]
        self.assertEqual(limits["rate_limit_per_minute"], 20)
        self.assertEqual(limits["upload_max_bytes"], 4 * 1024 * 1024)
        with mock.patch.dict(
            os.environ,
            {
                "ASTRODASH_API_RATE_LIMIT_PER_MINUTE": "7",
                "ASTRODASH_API_MAX_CONCURRENT": "3",
                "ASTRODASH_API_UPLOAD_MAX_BYTES": "12345",
            },
        ):
            document = self.document()
        self.assertEqual(
            document["info"]["x-limits"],
            {
                "rate_limit_per_minute": 7,
                "max_concurrent": 3,
                "upload_max_bytes": 12345,
            },
        )
        self.assertIn(
            "7 classification and redshift requests", document["info"]["description"]
        )
        self.assertIn("12345 bytes", document["info"]["description"])

    def test_no_credential_gated_model_id_appears(self):
        text = json.dumps(self.document())
        for definition in model_registry.MODELS:
            if definition.requires_credential:
                self.assertNotIn(definition.id, text)

    def test_the_document_is_served_without_sign_in_while_classification_is_off(self):
        with mock.patch.dict(
            os.environ, {"ASTRODASH_API_CLASSIFICATION_ENABLED": "false"}
        ):
            response = self.client.get(DOCUMENT)
        self.assertEqual(response.status_code, 200)

    def test_the_error_codes_are_the_contract_codes(self):
        schema = self.document()["components"]["schemas"]["ContractError"]
        self.assertEqual(
            set(schema["properties"]["code"]["enum"]), set(contract.CODE_DESCRIPTIONS)
        )


@override_settings(CACHES=fresh_caches())
class DocumentedProcessTests(SimpleTestCase):
    """The documentation checks that used to skip in the container."""

    def process(self):
        return self.client.get(DOCUMENT).json()["paths"]["/process"]["post"]

    def test_the_params_description_names_the_parameter_the_view_reads(self):
        """Renaming the parameter on either side alone breaks this check."""
        described = self.process()["requestBody"]["content"]["multipart/form-data"][
            "schema"
        ]["properties"]["params"]["description"]
        self.assertIn("objectName", described)
        self.assertNotIn("oscRef", json.dumps(self.client.get(DOCUMENT).json()))

    def test_every_process_status_is_documented(self):
        documented = self.process()["responses"]
        for status in PROCESS_STATUSES:
            self.assertIn(status, documented)

    def test_the_documented_409_body_is_the_one_the_view_serializes(self):
        document = self.client.get(DOCUMENT).json()
        ref = document["paths"]["/process"]["post"]["responses"]["409"]["content"][
            "application/json"
        ]["schema"]["$ref"]
        schema = document["components"]["schemas"][ref.rsplit("/", 1)[-1]]
        self.assertIn("message", schema["properties"])
        self.assertEqual(
            set(schema["properties"]["objects"]["items"]["properties"]),
            AMBIGUOUS_OBJECT_KEYS,
        )


class RefusalsMatchTheErrorSchemaTests(SimpleTestCase):
    """Each refusal the reopened and closed routes give validates against the schema."""

    def setUp(self):
        with override_settings(CACHES=fresh_caches()):
            self.schema = self.client.get(DOCUMENT).json()["components"]["schemas"][
                "ContractError"
            ]

    def assertMatchesSchema(self, response, status: int):
        self.assertEqual(response.status_code, status, response.content)
        jsonschema.validate(response.json(), self.schema)

    def classify(self, params=None, **data):
        data["params"] = json.dumps(
            params if params is not None else {"modelType": "dash"}
        )
        return self.client.post(CLASSIFY, data=data, REMOTE_ADDR="203.0.113.7")

    def test_contract_refusals(self):
        with classification_open(), ClassifyServices():
            self.assertMatchesSchema(self.classify({}), 400)
            self.assertMatchesSchema(
                self.classify({"modelType": "dash", "smothing": 1}), 400
            )
            self.assertMatchesSchema(self.client.get(CLASSIFY), 405)
            self.assertMatchesSchema(self.client.get(f"{API_PREFIX}/nope"), 404)
        self.assertMatchesSchema(
            self.client.post(reverse("astrodash_api:upload_model")), 401
        )
        self.assertMatchesSchema(
            self.client.post(reverse("astrodash_api:batch_process")), 403
        )
        self.assertMatchesSchema(self.classify(), 403)

    def test_ambiguous_designation_refusal(self):
        services = ClassifyServices()
        services.spectrum.get_spectrum_data.side_effect = AmbiguousDesignationException(
            "2002",
            [{"designation": "SN 2002ap", "object_type": "SN Ic", "redshift": 0.002}],
        )
        with classification_open(), services:
            self.assertMatchesSchema(
                self.classify({"modelType": "dash", "objectName": "2002"}), 409
            )

    def test_guard_refusals(self):
        with classification_open(), ClassifyServices():
            with mock.patch.dict(os.environ, {"ASTRODASH_API_UPLOAD_MAX_BYTES": "10"}):
                self.assertMatchesSchema(self.classify(), 413)
            cache.add(f"{guard.API_SLOT_KEY_PREFIX}0", 1, 60)
            self.assertMatchesSchema(self.classify(), 503)
            cache.delete(f"{guard.API_SLOT_KEY_PREFIX}0")
            with mock.patch.dict(
                os.environ, {"ASTRODASH_API_RATE_LIMIT_PER_MINUTE": "1"}
            ):
                self.classify()
                self.assertMatchesSchema(self.classify(), 429)
        with classification_open(), mock.patch(
            "astrodash.api.guard.cache.get", side_effect=ConnectionError("down")
        ):
            self.assertMatchesSchema(self.classify(), 503)

    def test_redshift_refusal(self):
        with classification_open():
            response = self.client.post(
                reverse("astrodash_api:estimate_redshift"),
                data={
                    "file": SimpleUploadedFile("sn.dat", b"4000 1\n"),
                    "sn_type": "Ia",
                },
            )
        self.assertMatchesSchema(response, 400)
