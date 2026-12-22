"""No API classification carries a trust flag, and each says it is uncalibrated."""

import copy
import json
from unittest import mock

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from astrodash.api.projection import project_classification
from astrodash.tests import test_usage_classification_events as ui
from astrodash.tests.api_fixtures import ClassifyServices, classification_open

DASH_RESULT = {
    "best_matches": [
        {
            "type": "Ia-norm",
            "age": "2 to 6",
            "probability": 0.61,
            "redshift": 0.02,
            "rlap": 9.1,
            "reliable": True,
        },
        {
            "type": "Ia-91T",
            "age": "2 to 6",
            "probability": 0.2,
            "redshift": 0.02,
            "reliable": False,
        },
    ],
    "best_match": {
        "type": "Ia",
        "age": "2 to 6",
        "probability": 0.81,
        "redshift": 0.02,
        "reliable": True,
    },
    "reliable_matches": True,
    "embedding": [0.1] * 1024,
    "class_probabilities": {"Ia-norm": 0.61, "Ia-91T": 0.2},
}
ONED_CNN_RESULT = {
    "best_matches": [{"type": "II", "probability": 0.7, "reliable": True}],
    "best_match": {"type": "II", "probability": 0.7, "reliable": True},
}
USER_RESULT = {
    "best_matches": [
        {"type": "Ia", "age": "N/A", "probability": 0.9, "reliable": True}
    ],
    "best_match": {"type": "Ia", "age": "N/A", "probability": 0.9, "reliable": True},
    "reliable_matches": True,
}


def keys_at_any_depth(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from keys_at_any_depth(item)
    elif isinstance(value, list):
        for item in value:
            yield from keys_at_any_depth(item)


class ProjectionTests(SimpleTestCase):
    def test_a_dash_result_from_the_api_has_no_trust_flags_or_embedding(self):
        with classification_open(), ClassifyServices(
            results=copy.deepcopy(DASH_RESULT)
        ):
            response = self.client.post(
                reverse("astrodash_api:process_spectrum"),
                data={"params": json.dumps({"modelType": "dash"})},
            )
        self.assertEqual(response.status_code, 200)
        text = response.content.decode()
        self.assertNotIn("reliable", text)
        self.assertNotIn("embedding", text)

    def test_oned_cnn_and_user_results_have_no_reliable_key_at_any_depth(self):
        for result, model in (
            (ONED_CNN_RESULT, "1dCNN_z"),
            (USER_RESULT, "user_uploaded"),
        ):
            projected = project_classification(copy.deepcopy(result), model)
            self.assertFalse(
                [k for k in keys_at_any_depth(projected) if k.startswith("reliable")]
            )

    def test_every_classification_says_its_probability_is_uncalibrated(self):
        for result, model in (
            (DASH_RESULT, "dash"),
            (ONED_CNN_RESULT, "1dCNN_z"),
            (USER_RESULT, "user_uploaded"),
            ({}, "1dCNN_noz"),
        ):
            projected = project_classification(copy.deepcopy(result), model)
            self.assertEqual(projected["calibration"], "uncalibrated")
            for match in projected.get("best_matches", []):
                self.assertEqual(match["calibration"], "uncalibrated")
            if "best_match" in projected:
                self.assertEqual(projected["best_match"]["calibration"], "uncalibrated")

    def test_the_answer_itself_is_unchanged(self):
        projected = project_classification(copy.deepcopy(DASH_RESULT), "dash")
        self.assertEqual(
            projected["class_probabilities"], DASH_RESULT["class_probabilities"]
        )
        self.assertNotIn("calibration", projected["class_probabilities"])
        for before, after in zip(
            DASH_RESULT["best_matches"], projected["best_matches"]
        ):
            for field in ("type", "age", "probability", "redshift"):
                self.assertEqual(after[field], before[field])
        self.assertEqual(projected["best_match"]["probability"], 0.81)

    def test_the_projection_leaves_the_classifier_result_alone(self):
        result = copy.deepcopy(DASH_RESULT)
        project_classification(result, "dash")
        self.assertEqual(result, DASH_RESULT)


class WebPageMarkerTests(ui.ClassifyEventTestCase):
    """The page's reliability column, for a model that needs no template file."""

    MODEL = "1dCNN_noz"

    def setUp(self):
        self.select_model(self.MODEL)

    def test_the_web_classify_page_still_shows_its_reliability_marker(self):
        patches = ui.classify_services(ui.upload_spectrum(), self.MODEL)
        result = copy.deepcopy(ONED_CNN_RESULT)
        patches[2] = mock.patch(
            "astrodash.ui_views.get_classification_service",
            return_value=mock.MagicMock(
                classify_spectrum=mock.AsyncMock(
                    return_value=mock.MagicMock(model_type=self.MODEL, results=result)
                )
            ),
        )
        data = ui.classify_post(self.MODEL)
        data.pop("supernova_name")
        data["file"] = ui.spectrum_file()
        for patcher in patches:
            patcher.start()
        try:
            response = self.client.post(reverse("astrodash:classify"), data=data)
        finally:
            for patcher in patches:
                patcher.stop()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<span class="badge badge-success">Yes</span>')
