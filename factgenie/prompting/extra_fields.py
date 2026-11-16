#!/usr/bin/env python3
"""
The extra fields of an LLM evaluation campaign (flags, options, sliders, text fields): the follow-up prompt and the
transforms that a prompting strategy appends to ask for them.

- `followup_prompt(config, with_context)`: the prompt text, built here and nowhere else (the form asks the server).
- `steps(config, conversation_field, annotations_field)`: the transforms to append; empty without extra fields.
"""
from factgenie.prompting import transforms as t

PROMPT_FIELD = "extra_fields_prompt"
RESPONSE_FIELD = "extra_fields_response"
JSON_FIELD = "extra_fields_json"
THINKING_FIELD = "extra_fields_thinking_trace"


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
    return {"flags": flags, "options": options, "sliders": sliders, "text_fields": text_fields}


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
        '  "text_fields": {"Label": "free text"}',
        "}",
        "",
        "Rules:",
        "- Include every configured field exactly once.",
        "- For flags, return only true or false values.",
        "- For options, return one of the listed option values exactly.",
        "- For sliders, return a numeric value inside the allowed range.",
        "- For text fields, return a string. Use an empty string when there is nothing to add.",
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

    return "\n".join(lines)


def steps(config: dict, conversation_field: str | None, annotations_field: str) -> list[t.Transform]:
    """
    The transforms that ask for the extra fields and add `flags`, `options`, `sliders` and `text_fields` to the
    example; `[]` when no extra field is configured. With a `conversation_field` the question continues that chat;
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
    return [PROMPT_FIELD, THINKING_FIELD] if enabled(config) else []
