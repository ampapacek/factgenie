#!/usr/bin/env python3
"""
The extra fields of an LLM evaluation campaign (flags, options, sliders, text fields, text lists): the follow-up
prompt and the transforms that a prompting strategy appends to ask for them.

- `followup_prompt(config, with_context)`: the prompt text, built here and nowhere else (the form asks the server).
- `steps(config, conversation_field, annotations_field)`: the transforms to append; empty without extra fields.
"""
import json

from factgenie.campaign_config import TEXT_LIST_EMPTY_LABEL
from factgenie.prompting import transforms as t

PROMPT_FIELD = "extra_fields_prompt"
RESPONSE_FIELD = "extra_fields_response"
JSON_FIELD = "extra_fields_json"
THINKING_FIELD = "extra_fields_thinking_trace"
TEXT_LISTS_PROBLEMS_FIELD = t.ParseExtraFields.TEXT_LISTS_PROBLEMS


def _label(value) -> str:
    value = value.get("label") if isinstance(value, dict) else value
    return str(value).strip() if value is not None else ""


def _text_lists(value) -> list[dict]:
    """The text lists of a config (stored or as the form sends them) with what the prompt and the parser need."""
    lists = []
    for text_list in value if isinstance(value, list) else []:
        if not isinstance(text_list, dict) or not _label(text_list):
            continue
        groups = []
        for group in text_list.get("choice_groups") or []:
            if not isinstance(group, dict) or not _label(group):
                continue
            options = [_label(o) for o in group.get("options") or [] if _label(o)]
            if not options:
                continue
            defaults = [d for d in group.get("default_values") or [] if d in options]
            groups.append(
                {
                    "label": _label(group),
                    "options": options,
                    "multiple": group.get("multiple") is True,
                    "required": group.get("required") is True,
                    "default_values": defaults,
                }
            )
        max_items = text_list.get("max_items")
        lists.append(
            {
                "label": _label(text_list),
                "description": str(text_list.get("description") or "").strip(),
                "max_items": max_items if isinstance(max_items, int) and not isinstance(max_items, bool) else None,
                "empty_confirmation": text_list.get("empty_confirmation") is True,
                "empty_label": str(text_list.get("empty_label") or "").strip() or TEXT_LIST_EMPTY_LABEL,
                "choice_groups": groups,
            }
        )
    return lists


def _clean(config: dict) -> dict:
    flags = [f.strip() for f in config.get("flags") or [] if isinstance(f, str) and f.strip()]

    options = []
    for option in config.get("options") or []:
        if not isinstance(option, dict):
            continue
        label = str(option.get("label", "")).strip()
        values = [str(v).strip() for v in option.get("values") or [] if str(v).strip()]
        if label and values:
            options.append({"label": label, "values": values})

    sliders = []
    for slider in config.get("sliders") or []:
        if isinstance(slider, dict) and str(slider.get("label", "")).strip():
            sliders.append({**slider, "label": str(slider["label"]).strip()})

    text_fields = [f.strip() for f in config.get("text_fields") or [] if isinstance(f, str) and f.strip()]
    return {
        "flags": flags,
        "options": options,
        "sliders": sliders,
        "text_fields": text_fields,
        "text_lists": _text_lists(config.get("text_lists")),
    }


def enabled(config: dict) -> bool:
    return any(_clean(config).values())


def followup_prompt(config: dict, with_context: bool = False, annotations_field: str = "annotations_raw") -> str:
    """
    The prompt of the follow-up question. `with_context` repeats the text, the data and the annotations, for a
    follow-up that is not part of the same conversation. A custom `extra_fields_prompt_template` is used as it is,
    with `{annotations}` standing for the annotations field.
    """
    custom = str(config.get("extra_fields_prompt_template") or "").strip()
    if custom:
        return custom.replace("{annotations}", f"{{{annotations_field}}}")

    fields = _clean(config)
    lines = []
    if with_context:
        lines += [
            "You are reviewing the same evaluation example described below.",
            "",
            "Text:",
            "{text}",
            "",
            "Source data:",
            "{data}",
            "",
            "Span annotations already generated:",
            f"{{{annotations_field}}}",
            "",
        ]
    else:
        lines += [
            "You have already completed the span annotations for this example.",
            "Now answer the additional evaluation fields for the same example.",
            "",
        ]

    lines += [
        "Return valid JSON only. Do not include markdown fences or any extra commentary.",
        "",
        "Use this JSON shape:",
        "{",
        '  "flags": {"Label": true},',
        '  "options": {"Label": "selected value"},',
        '  "sliders": {"Label": 0},',
        '  "text_fields": {"Label": "free text"}' + ("," if fields["text_lists"] else ""),
    ]
    if fields["text_lists"]:
        # the choices are shown only when a list has them, with the labels of the first such list
        groups = next((l["choice_groups"] for l in fields["text_lists"] if l["choice_groups"]), [])
        choices = ""
        if groups:
            labels = ", ".join(f'{json.dumps(g["label"], ensure_ascii=False)}: "value"' for g in groups)
            choices = ', "choices": {' + labels + "}"
        lines += ['  "text_lists": {"List label": [{"text": "item text"' + choices + "}]}"]
    lines += [
        "}",
        "",
        "Rules:",
        "- Include every configured field exactly once.",
        "- For flags, return only true or false values.",
        "- For options, return one of the listed option values exactly.",
        "- For sliders, return a numeric value inside the allowed range.",
        "- For text fields, return a string. Use an empty string when there is nothing to add.",
    ]
    if fields["text_lists"]:
        lines += [
            "- For text lists, return a list of items for each configured list, or [] when there is nothing to add.",
            "  Give each item a short text and, for each choice, one of its listed values exactly",
            "  (a list of values where several are allowed).",
        ]

    if fields["flags"]:
        lines += ["", "Flags:"] + [f'- "{label}"' for label in fields["flags"]]
    if fields["options"]:
        lines += ["", "Options:"]
        lines += [f'- "{o["label"]}": {", ".join(o["values"])}' for o in fields["options"]]
    if fields["sliders"]:
        lines += ["", "Sliders:"]
        lines += [
            f'- "{s["label"]}": min={s.get("min")}, max={s.get("max")}, step={s.get("step")}' for s in fields["sliders"]
        ]
    if fields["text_fields"]:
        lines += ["", "Text fields:"] + [f'- "{label}"' for label in fields["text_fields"]]
    if fields["text_lists"]:
        lines += ["", "Text lists:"]
        for text_list in fields["text_lists"]:
            lines += [_text_list_line(text_list)]
            if text_list["empty_confirmation"]:
                lines += [f"  Return [] when: {text_list['empty_label']}"]
            if text_list["choice_groups"]:
                lines += ["  Choices for each item:"]
                for group in text_list["choice_groups"]:
                    kind = "one or more of" if group["multiple"] else "one of"
                    required = " (required)" if group["required"] else ""
                    lines += [f'  - "{group["label"]}"{required}: {kind} {", ".join(group["options"])}']

    return "\n".join(lines)


def _text_list_line(text_list: dict) -> str:
    line = f'- "{text_list["label"]}"'
    if text_list["description"]:
        line += f": {text_list['description']}"
    if text_list["max_items"] is not None:
        line += f" At most {text_list['max_items']} items."
    return line


def steps(config: dict, conversation_field: str | None, annotations_field: str) -> list[t.Transform]:
    """
    The transforms that ask for the extra fields and add `flags`, `options`, `sliders`, `text_fields` and
    `text_lists` (with `text_lists_problems`) to the example; `[]` when no extra field is configured. With a `conversation_field` the question continues that chat;
    without one it is asked on its own and repeats the context.
    """
    if not enabled(config):
        return []
    fields = _clean(config)
    prompt = followup_prompt(config, with_context=conversation_field is None, annotations_field=annotations_field)

    if conversation_field is not None:
        ask = [
            t.ConverseLLM(PROMPT_FIELD, conversation_field),
            t.ConversationExtractResponse(conversation_field, RESPONSE_FIELD),
            t.ConversationExtractResponse(
                conversation_field, THINKING_FIELD, conversation_key=t.ConverseLLM.REASONING_CONTENT, default=""
            ),
        ]
    else:
        ask = [t.AskPrompt(PROMPT_FIELD, RESPONSE_FIELD, reasoning_field=THINKING_FIELD)]

    return [
        t.ApplyTemplate(prompt, PROMPT_FIELD),
        t.Log(text="Extra fields prompt: ", field=PROMPT_FIELD, log_level="debug"),
        *ask,
        t.ExtractJson(RESPONSE_FIELD, JSON_FIELD),
        t.ParseExtraFields(JSON_FIELD, **fields),
    ]


def metadata_fields(config: dict) -> list[str]:
    """The fields the strategy adds to the record metadata."""
    if not enabled(config):
        return []
    fields = [PROMPT_FIELD, THINKING_FIELD]
    if _clean(config)["text_lists"]:
        fields.append(TEXT_LISTS_PROBLEMS_FIELD)
    return fields
