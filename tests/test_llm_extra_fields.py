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
                "models": ["gpt-4.1"],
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
                "models": ["m"],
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


# -----------------
# Text lists
# -----------------

TEXT_LIST = {
    "label": "What is missing",
    "description": "Write each missing fact as its own item.",
    "placeholder": "Describe the missing fact",
    "max_items": 2,
    "required": False,
    "empty_confirmation": True,
    "empty_label": "Nothing missing",
    "choice_groups": [
        {
            "label": "Important",
            "multiple": False,
            "required": True,
            "default_values": [],
            "options": [{"label": "Yes", "code": "CODE-IMP"}, {"label": "No", "code": None}],
        },
        {
            "label": "Where",
            "multiple": True,
            "required": False,
            "default_values": ["Text"],
            "options": [{"label": "Text", "code": None}, {"label": "Data", "code": None}],
        },
    ],
}
PLAIN_LIST = {"label": "Notes", "empty_confirmation": False, "choice_groups": []}


def list_config(*lists):
    return make_base_config() | {"text_lists": [json.loads(json.dumps(x)) for x in (lists or (TEXT_LIST,))]}


def parse_lists(answer, *lists):
    definitions = extra_fields._clean(list_config(*lists))["text_lists"]
    problems = []
    return ParseExtraFields.parse_text_lists(answer, definitions, problems), problems


class TextListPromptTests(unittest.TestCase):
    def test_lists_alone_switch_the_follow_up_on(self):
        self.assertTrue(extra_fields.enabled(list_config()))

    def test_prompt_names_lists_choices_and_values(self):
        prompt = extra_fields.followup_prompt(list_config())
        self.assertIn('"text_lists": {"List label"', prompt)
        self.assertIn('- "What is missing": Write each missing fact as its own item. At most 2 items.', prompt)
        self.assertIn("Return [] when: Nothing missing", prompt)
        self.assertIn('- "Important" (required): one of Yes, No', prompt)
        self.assertIn('- "Where": one or more of Text, Data', prompt)
        # codes and page-only settings stay out
        self.assertNotIn("CODE-IMP", prompt)
        self.assertNotIn("Describe the missing fact", prompt)

    def test_json_example_has_choices_only_when_a_list_has_them(self):
        with_choices = extra_fields.followup_prompt(list_config())
        self.assertIn('"choices": {"Important": "value", "Where": "value"}', with_choices)
        self.assertNotIn("Choice label", with_choices)
        plain = extra_fields.followup_prompt(list_config(PLAIN_LIST))
        self.assertIn('"text_lists": {"List label": [{"text": "item text"}]}', plain)
        self.assertNotIn("choices", plain.split("Rules:")[0])

    def test_prompt_without_lists_is_unchanged(self):
        config = make_extra_config()
        self.assertEqual(
            extra_fields.followup_prompt(config), extra_fields.followup_prompt(config | {"text_lists": []})
        )
        self.assertNotIn("text_lists", extra_fields.followup_prompt(config))

    def test_route_passes_the_lists(self):
        from factgenie.app import app

        app.config.update({"TESTING": True, "login": {"active": False}, "host_prefix": ""})
        form_list = {
            "label": "Missing",
            "description": "",
            "empty_confirmation": False,
            "choice_groups": [{"label": "Seen", "options": [{"label": "Yes", "code": None}, {"label": "No"}]}],
        }
        answer = app.test_client().post("/llm_eval/extra_fields_prompt", json={"textLists": [form_list]}).get_json()
        self.assertTrue(answer["enabled"])
        self.assertIn('- "Missing"', answer["prompt"])
        self.assertIn('- "Seen": one of Yes, No', answer["prompt"])


class TextListParserTests(unittest.TestCase):
    def test_valid_answer(self):
        lists, problems = parse_lists(
            {"What is missing": [{"text": " The date ", "choices": {"Important": "Yes", "Where": ["Text", "Data"]}}]}
        )
        self.assertEqual(
            lists,
            [
                {
                    "label": "What is missing",
                    "empty_confirmed": False,
                    "items": [
                        {
                            "text": "The date",
                            "choices": [
                                {"label": "Important", "values": ["Yes"]},
                                {"label": "Where", "values": ["Text", "Data"]},
                            ],
                        }
                    ],
                }
            ],
        )
        self.assertEqual(problems, [])

    def test_values_as_string_or_list_and_any_case(self):
        lists, problems = parse_lists(
            {"what is missing": [{"text": "x", "choices": {"important": ["no"], "Where": "data"}}]}
        )
        self.assertEqual(
            lists[0]["items"][0]["choices"],
            [{"label": "Important", "values": ["No"]}, {"label": "Where", "values": ["Data"]}],
        )
        self.assertEqual(problems, [])

    def test_empty_list_is_confirmed_only_with_confirmation(self):
        lists, problems = parse_lists({"What is missing": [], "Notes": []}, TEXT_LIST, PLAIN_LIST)
        self.assertEqual([t["empty_confirmed"] for t in lists], [True, False])
        self.assertEqual(problems, [])

    def test_bad_answers_are_cleaned_and_noted(self):
        answer = {
            "What is missing": [
                {"text": "a", "choices": {"Important": ["Yes", "No"], "Where": ["Text", "Maybe"], "Colour": "red"}},
                {"text": "  ", "choices": {}},
                {"text": "b", "choices": {"Important": "Perhaps"}},
                {"text": "c"},
            ],
            "Unknown": [{"text": "z"}],
        }
        lists, problems = parse_lists(answer)
        items = lists[0]["items"]
        self.assertEqual([i["text"] for i in items], ["a", "b"])
        self.assertEqual(
            items[0]["choices"], [{"label": "Important", "values": ["Yes"]}, {"label": "Where", "values": ["Text"]}]
        )
        self.assertEqual(
            items[1]["choices"], [{"label": "Important", "values": []}, {"label": "Where", "values": ["Text"]}]
        )
        self.assertFalse(lists[0]["empty_confirmed"])
        expected = [
            "text_lists['Unknown']: not a list of the campaign, dropped",
            "text_lists['What is missing'][0].choices['Colour']: not a choice of the list, dropped",
            "text_lists['What is missing'][0].choices['Important']: 2 values for a single choice, the first kept",
            "text_lists['What is missing'][0].choices['Where']: 'Maybe' is not one of its values, dropped",
            "text_lists['What is missing'][1]: no text, dropped",
            "text_lists['What is missing'][2].choices['Important']: 'Perhaps' is not one of its values, dropped",
            "text_lists['What is missing'][2].choices['Where']: no value, the default Text filled in",
            "text_lists['What is missing'][3].choices['Where']: no value, the default Text filled in",
            "text_lists['What is missing']: 3 items, the first 2 kept",
        ]
        self.assertEqual(sorted(problems), sorted(expected))

    def test_missing_or_malformed_lists_are_saved_empty(self):
        for answer, first in [
            (None, "text_lists: missing from the answer"),
            ("nothing", "text_lists: not an object, every list saved empty"),
        ]:
            lists, problems = parse_lists(answer)
            self.assertEqual(lists, [{"label": "What is missing", "empty_confirmed": False, "items": []}])
            self.assertEqual(problems[0], first)
        lists, problems = parse_lists({"What is missing": "nothing"})
        self.assertEqual(lists[0]["items"], [])
        self.assertFalse(lists[0]["empty_confirmed"])
        self.assertEqual(problems, ["text_lists['What is missing']: not a list, saved empty"])

    def test_strategy_fills_lists_and_the_record_has_the_human_shape(self):
        config = list_config()
        answer = json.dumps(
            {"text_lists": {"What is missing": [{"text": "The date", "choices": {"Important": "Yes"}}]}}
        )
        api = SequenceAPI([{"content": annotation_json()}, {"content": answer}])
        result = StructuredAnnotationStrategy(config, CampaignMode.LLM_EVAL).get_output(api, {"q": "Q"}, "hello world")
        self.assertIn("What is missing", api.calls[1][-1]["content"])
        self.assertEqual(
            result["metadata"]["text_lists_problems"],
            ["text_lists['What is missing'][0].choices['Where']: no value, the default Text filled in"],
        )

        import factgenie.workflows as workflows

        campaign = SimpleNamespace(metadata={"id": "c", "config": config})
        row = {
            "dataset": "d",
            "split": "s",
            "example_idx": 0,
            "annotator_id": "a",
            "setup_id": "m",
            "annotator_group": 0,
        }
        record = workflows.build_record(CampaignMode.LLM_EVAL, campaign, row, {**result, "output": "hello world"})
        [text_list] = record["text_lists"]
        [item] = text_list["items"]
        self.assertTrue(isinstance(item["id"], str) and item["id"])
        self.assertEqual(
            {k: v for k, v in item.items() if k != "id"},
            {
                "text": "The date",
                "choices": [{"label": "Important", "values": ["Yes"]}, {"label": "Where", "values": ["Text"]}],
            },
        )
        self.assertEqual(text_list["label"], "What is missing")
        self.assertEqual(len(record["metadata"]["text_lists_problems"]), 1)

    def test_record_without_lists_is_unchanged(self):
        import factgenie.workflows as workflows

        campaign = SimpleNamespace(metadata={"id": "c", "config": make_base_config()})
        row = {
            "dataset": "d",
            "split": "s",
            "example_idx": 0,
            "annotator_id": "a",
            "setup_id": "m",
            "annotator_group": 0,
        }
        record = workflows.build_record(CampaignMode.LLM_EVAL, campaign, row, {"output": "x", "annotations": []})
        self.assertNotIn("text_lists", record)
        self.assertNotIn("text_lists_problems", record["metadata"])

    def test_required_choice_without_value_is_noted_by_the_record_check(self):
        import factgenie.workflows as workflows

        config = list_config()
        lists, problems = parse_lists({"What is missing": [{"text": "x"}]})
        campaign = SimpleNamespace(metadata={"id": "c", "config": config})
        row = {
            "dataset": "d",
            "split": "s",
            "example_idx": 0,
            "annotator_id": "a",
            "setup_id": "m",
            "annotator_group": 0,
        }
        result = {"output": "x", "text_lists": lists, "metadata": {"text_lists_problems": problems}}
        record = workflows.build_record(CampaignMode.LLM_EVAL, campaign, row, result)
        self.assertIn(
            "textLists['What is missing'].items[0].choices['Important']: required, no value chosen",
            record["metadata"]["text_lists_problems"],
        )
