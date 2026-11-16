import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import litellm

from factgenie.campaign import CampaignMode
from factgenie.llm_campaign import parse_llm_eval_config
from factgenie.prompting import extra_fields
from factgenie.prompting.model_apis import MockingAPI
from factgenie.prompting.strategies.eval_default import StructuredAnnotationStrategy
from factgenie.prompting.strategies.eval_raw_output import RawOutputAnnotationStrategy
from factgenie.prompting.strategies.eval_sentence_split import (
    SentenceSplitAnnotationStrategy,
)
from factgenie.prompting.transforms import ExtraFieldsUnreadable, ParseExtraFields


class SequenceAPI(MockingAPI):
    def __init__(self, responses):
        super().__init__()
        self.responses = list(responses)
        self.calls = []

    def call_model_once(self, messages, model_service, prompt_strat_kwargs):
        self.calls.append(messages)
        payload = self.responses.pop(0)
        response = litellm.completion(model="gemini/gemini-2.0-flash", mock_response=payload["content"])
        reasoning = payload.get("reasoning")
        if reasoning is not None:
            response["choices"][0]["message"].reasoning_content = reasoning
        return response


def make_base_config():
    return {
        "annotation_span_categories": [{"name": "Issue", "description": "Issue label"}],
        "annotation_overlap_allowed": False,
        "annotation_granularity": "words",
        "prompt_template": "Annotate: {text}",
        "extra_args": {"with_reason": True},
    }


def make_extra_config():
    return make_base_config() | {
        "flags": ["Needs review"],
        "options": [{"label": "Severity", "values": ["low", "medium", "high"]}],
        "sliders": [{"label": "Confidence", "min": "1", "max": "5", "step": "1"}],
        "text_fields": ["Notes"],
    }


def annotation_json(span_text="world"):
    return f'{{"annotations": [{{"text": "{span_text}", "annotation_type": 0, "reason": "reason"}}]}}'


def extra_fields_json():
    return (
        '{"flags": {"Needs review": true}, '
        '"options": {"Severity": "high"}, '
        '"sliders": {"Confidence": 4}, '
        '"text_fields": {"Notes": "Check source"}}'
    )


class LlmExtraFieldsTests(unittest.TestCase):
    def test_parse_llm_eval_config_preserves_extra_fields(self):
        parsed = parse_llm_eval_config(
            {
                "apiProvider": "openai",
                "modelName": "gpt-4.1",
                "promptStrat": "default",
                "promptTemplate": "Annotate",
                "systemMessage": "",
                "annotationSpanCategories": [{"name": "Issue", "color": "red", "description": "Issue label"}],
                "flags": ["Needs review"],
                "options": [{"label": "Severity", "values": ["low", "high"]}],
                "sliders": [{"label": "Confidence", "min": "1", "max": "5", "step": "1"}],
                "textFields": ["Notes"],
                "extraFieldsPromptTemplate": "Follow up on {annotations}",
            }
        )

        self.assertEqual(parsed["flags"], ["Needs review"])
        self.assertEqual(parsed["options"], [{"label": "Severity", "values": ["low", "high"]}])
        self.assertEqual(
            parsed["sliders"],
            [{"label": "Confidence", "min": "1", "max": "5", "step": "1"}],
        )
        self.assertEqual(parsed["text_fields"], ["Notes"])
        self.assertEqual(parsed["extra_fields_prompt_template"], "Follow up on {annotations}")

    def test_parse_extra_fields_transform(self):
        transform = ParseExtraFields(
            "extra_fields_json",
            flags=["Needs review"],
            options=[{"label": "Severity", "values": ["low", "medium", "high"]}],
            sliders=[{"label": "Confidence", "min": "1", "max": "5", "step": "1"}],
            text_fields=["Notes"],
        )

        result = transform([{"extra_fields_json": extra_fields_json()}], MockingAPI())[0]

        self.assertEqual(result["flags"], [{"label": "Needs review", "value": True}])
        self.assertEqual(
            result["options"],
            [
                {
                    "label": "Severity",
                    "index": 2,
                    "value": "high",
                    "optionList": ["Select an option...", "low", "medium", "high"],
                }
            ],
        )
        self.assertEqual(
            result["sliders"],
            [{"label": "Confidence", "value": 4, "min": 1, "max": 5, "step": 1}],
        )
        self.assertEqual(result["text_fields"], [{"label": "Notes", "value": "Check source"}])

    def test_default_strategy_keeps_one_turn_without_extra_fields(self):
        api = SequenceAPI([{"content": annotation_json(), "reasoning": "ann-trace"}])

        result = StructuredAnnotationStrategy(make_base_config(), CampaignMode.LLM_EVAL).get_output(
            api,
            {"question": "Q"},
            "hello world",
        )

        self.assertEqual(len(api.calls), 1)
        self.assertTrue(result["annotations"])
        self.assertNotIn("extra_fields_prompt", result["metadata"])

    def test_default_strategy_collects_extra_fields_in_second_turn(self):
        api = SequenceAPI(
            [
                {"content": annotation_json(), "reasoning": "ann-trace"},
                {"content": extra_fields_json(), "reasoning": "extra-trace"},
            ]
        )

        result = StructuredAnnotationStrategy(make_extra_config(), CampaignMode.LLM_EVAL).get_output(
            api,
            {"question": "Q"},
            "hello world",
        )

        self.assertEqual(len(api.calls), 2)
        self.assertEqual(len(api.calls[1]), 3)
        self.assertIn("Needs review", api.calls[1][-1]["content"])
        self.assertTrue(result["flags"][0]["value"])
        self.assertEqual(result["options"][0]["value"], "high")
        self.assertEqual(result["sliders"][0]["value"], 4)
        self.assertEqual(result["text_fields"][0]["value"], "Check source")
        self.assertEqual(result["metadata"]["extra_fields_thinking_trace"], "extra-trace")

    def test_default_strategy_uses_custom_extra_fields_prompt_template(self):
        config = make_extra_config() | {
            "extra_fields_prompt_template": "Custom follow-up.\nAnnotations:\n{annotations}\nText:\n{text}"
        }
        api = SequenceAPI(
            [
                {"content": annotation_json(), "reasoning": "ann-trace"},
                {"content": extra_fields_json(), "reasoning": "extra-trace"},
            ]
        )

        StructuredAnnotationStrategy(config, CampaignMode.LLM_EVAL).get_output(api, {"question": "Q"}, "hello world")

        self.assertEqual(len(api.calls), 2)
        self.assertIn("Custom follow-up.", api.calls[1][-1]["content"])
        self.assertIn(annotation_json(), api.calls[1][-1]["content"])
        self.assertIn("hello world", api.calls[1][-1]["content"])

    def test_parse_raw_strategy_collects_extra_fields(self):
        api = SequenceAPI(
            [
                {"content": f"before\n{annotation_json()}\nafter", "reasoning": "raw-trace"},
                {"content": extra_fields_json(), "reasoning": "extra-raw"},
            ]
        )

        result = RawOutputAnnotationStrategy(make_extra_config(), CampaignMode.LLM_EVAL).get_output(
            api,
            {"question": "Q"},
            "hello world",
        )

        self.assertEqual(len(api.calls), 2)
        self.assertTrue(result["annotations"])
        self.assertEqual(result["options"][0]["index"], 2)
        self.assertEqual(result["metadata"]["extra_fields_thinking_trace"], "extra-raw")

    def test_sentence_split_collects_extra_fields_once_after_unify(self):
        config = make_extra_config() | {"prompt_template": "Annotate: {part}"}
        api = SequenceAPI(
            [
                {"content": annotation_json("First")},
                {"content": annotation_json("Second")},
                {"content": extra_fields_json(), "reasoning": "extra-sentence"},
            ]
        )

        result = SentenceSplitAnnotationStrategy(config, CampaignMode.LLM_EVAL).get_output(
            api,
            {"question": "Q"},
            "First sentence. Second sentence.",
        )

        self.assertEqual(len(api.calls), 3)
        self.assertIn("Span annotations already generated:", api.calls[-1][-1]["content"])
        self.assertTrue(result["flags"][0]["value"])
        self.assertEqual(len(result["annotations"]), 2)
        self.assertEqual(result["metadata"]["extra_fields_thinking_trace"], "extra-sentence")

    def test_unreadable_answer_is_an_error(self):
        for answer in ["I cannot say.", "[1, 2]", '{"text_fields": {"Notes": "x"}}']:
            api = SequenceAPI([{"content": annotation_json()}, {"content": answer}])
            with self.assertRaises(ExtraFieldsUnreadable, msg=answer):
                StructuredAnnotationStrategy(make_extra_config(), CampaignMode.LLM_EVAL).get_output(
                    api, {"question": "Q"}, "hello world"
                )

    def test_unreadable_answer_is_an_error_in_sentence_split(self):
        config = make_extra_config() | {"prompt_template": "Annotate: {part}"}
        api = SequenceAPI([{"content": annotation_json("First")}, {"content": "no json"}])
        with self.assertRaises(ExtraFieldsUnreadable):
            SentenceSplitAnnotationStrategy(config, CampaignMode.LLM_EVAL).get_output(api, {"q": "Q"}, "First.")

    def test_no_second_model_call_without_extra_fields(self):
        for strategy in (StructuredAnnotationStrategy, RawOutputAnnotationStrategy):
            api = SequenceAPI([{"content": annotation_json()}])
            result = strategy(make_base_config(), CampaignMode.LLM_EVAL).get_output(
                api, {"question": "Q"}, "hello world"
            )
            self.assertEqual(len(api.calls), 1)
            self.assertNotIn("flags", result)
            self.assertEqual(extra_fields.steps(make_base_config(), "conversation", "annotations_raw"), [])

    def test_blank_entries_do_not_switch_the_feature_on(self):
        config = make_base_config() | {"flags": ["  "], "options": [{"label": "A", "values": []}], "sliders": []}
        self.assertFalse(extra_fields.enabled(config))

    def test_followup_prompt_with_and_without_context(self):
        config = make_extra_config()
        plain = extra_fields.followup_prompt(config, with_context=False)
        context = extra_fields.followup_prompt(config, with_context=True)
        self.assertNotIn("{text}", plain)
        self.assertIn("{text}", context)
        self.assertIn("{annotations_raw}", context)
        for text in (plain, context):
            self.assertIn('- "Needs review"', text)
            self.assertIn('- "Severity": low, medium, high', text)
            self.assertIn('- "Confidence": min=1, max=5, step=1', text)
            self.assertIn('- "Notes"', text)

    def test_filled_fields_reach_the_saved_record(self):
        api = SequenceAPI([{"content": annotation_json()}, {"content": extra_fields_json()}])
        result = StructuredAnnotationStrategy(make_extra_config(), CampaignMode.LLM_EVAL).get_output(
            api, {"question": "Q"}, "hello world"
        )
        for key in ("flags", "options", "sliders", "text_fields"):
            self.assertTrue(result[key], key)

        import factgenie.workflows as workflows

        with tempfile.TemporaryDirectory() as tmp:
            campaign = SimpleNamespace(metadata={"id": "c", "config": {}, "last_run": 1})
            row = {
                "dataset": "d",
                "split": "s",
                "example_idx": 0,
                "annotator_id": "a",
                "setup_id": "m",
                "annotator_group": 0,
            }
            with mock.patch.object(workflows, "CAMPAIGN_DIR", tmp):
                workflows.save_record(CampaignMode.LLM_EVAL, campaign, row, {**result, "output": "hello world"})
            files = list((Path(tmp) / "c" / "files").glob("*.jsonl"))
            record = json.loads(files[0].read_text().splitlines()[0])
        self.assertEqual(record["flags"], [{"label": "Needs review", "value": True}])
        self.assertEqual(record["text_fields"], [{"label": "Notes", "value": "Check source"}])


class ExtraFieldsRouteTests(unittest.TestCase):
    def setUp(self):
        from factgenie.app import app

        app.config.update({"TESTING": True, "login": {"active": False}, "host_prefix": ""})
        self.client = app.test_client()

    def test_route_returns_the_default_prompt(self):
        payload = {"flags": ["Needs review"], "textFields": ["Notes"], "sliders": [], "options": []}
        answer = self.client.post("/llm_eval/extra_fields_prompt", json=payload).get_json()
        self.assertTrue(answer["enabled"])
        self.assertIn('- "Needs review"', answer["prompt"])
        self.assertIn('- "Notes"', answer["prompt"])
        self.assertNotIn("{text}", answer["prompt"])

        answer = self.client.post("/llm_eval/extra_fields_prompt", json=payload | {"promptStrat": "sentence_split"})
        self.assertIn("{text}", answer.get_json()["prompt"])
        self.assertIn("{annotations}", answer.get_json()["prompt"])

    def test_route_without_fields(self):
        answer = self.client.post("/llm_eval/extra_fields_prompt", json={"flags": [""]}).get_json()
        self.assertFalse(answer["enabled"])


class ConfigKeysTests(unittest.TestCase):
    def test_keys_are_accepted_in_llm_eval_and_refused_when_malformed(self):
        from factgenie.campaign_config import ConfigError, normalize

        config = parse_llm_eval_config(
            {
                "apiProvider": "openai",
                "modelName": "m",
                "promptTemplate": "Annotate",
                "annotationSpanCategories": [{"name": "Issue", "color": "red"}],
            }
        )
        self.assertEqual(config["flags"], [])
        self.assertIsNone(config["extra_fields_prompt_template"])

        for key, bad in [
            ("flags", "not a list"),
            ("flags", [""]),
            ("options", [{"label": "A"}]),
            ("sliders", [{"label": "S", "min": 5, "max": 1, "step": 1}]),
            ("text_fields", [3]),
            ("extra_fields_prompt_template", 3),
        ]:
            with self.assertRaises(ConfigError, msg=key):
                normalize({**config, key: bad}, "llm_eval")

    def test_keys_are_unknown_in_llm_gen(self):
        from factgenie.campaign_config import normalize

        warnings = []
        normalize({"api_provider": "openai", "model": "m", "prompt_template": "x", "flags": ["a"]}, "llm_gen", warnings)
        self.assertEqual(warnings, ["flags: unknown key"])


if __name__ == "__main__":
    unittest.main()
