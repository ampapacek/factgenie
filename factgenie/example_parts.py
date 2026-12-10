"""Optional parts of an example: its ID and named texts (M7).

Every part is optional and an example may have none. Nothing here knows what a part means: names come from the
dataset (HTML markers, or field names in `datasets.yml`) and are used as they are.
"""

import math
import re

import lxml.html

ID_MARKER = "example-id"
PART_ATTRIBUTE = "data-part"
# an element inside a part whose text is left out of the part (a button label, a "show more" toggle)
SKIP_ATTRIBUTE = "data-part-skip"
DEFAULT_LABEL = "example"


def _collapse(text):
    return re.sub(r"\s+", " ", text or "").strip()


BLOCK_TAGS = {
    "address",
    "br",
    "dd",
    "div",
    "dt",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "li",
    "p",
    "pre",
    "td",
    "th",
    "tr",
}


# characters lxml refuses (XML 1.0 forbids them); real inputs do contain some
CONTROL_CHARACTERS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _document(html):
    if not isinstance(html, str) or not html.strip():
        return None
    document = lxml.html.document_fromstring(CONTROL_CHARACTERS.sub(" ", html))
    # block elements end a word: `<li>a</li><li>b</li>` reads "a b", not "ab"
    for element in document.iter():
        if element.tag in BLOCK_TAGS:
            element.text = " " + (element.text or "")
            element.tail = " " + (element.tail or "")
    return document


# elements whose text a reader never sees: a filter must not match it, since it cannot be shown or highlighted
HIDDEN_TAGS = ("head", "script", "style", "template", "noscript")


def text_of(html):
    """The visible text of an HTML fragment or page: tags removed, whitespace collapsed, the `<head>` (with its
    `<title>`), scripts and styles left out."""
    document = _document(html)
    if document is None:
        return ""
    for element in document.xpath(" | ".join(f"//{tag}" for tag in HIDDEN_TAGS)):
        element.drop_tree()
    return _collapse(document.text_content())


# blocks set off by an empty line; the other BLOCK_TAGS start a new line
PARAGRAPH_TAGS = {"p", "pre", "h1", "h2", "h3", "h4", "h5", "h6"}
LIST_TAGS = {"ol", "ul"}


# what the markup adds between texts: a line break, an empty line; adjacent breaks merge into the larger one
LINE, GAP = "\x01", "\x02"


def _tidy(text):
    """The markers turned into line breaks, spaces collapsed, lines stripped."""
    text = re.sub(f"[ {LINE}{GAP}]*[{LINE}{GAP}][ {LINE}{GAP}]*", lambda m: "\n\n" if GAP in m.group() else "\n", text)
    return "\n".join(re.sub(r" +", " ", line).strip() for line in text.split("\n")).strip()


def _inner_text(element):
    pieces = [_collapse_keep_edges(element.text)]
    for child in element:
        pieces.append(_element_text(child))
        pieces.append(_collapse_keep_edges(child.tail))
    return "".join(pieces)


def _collapse_keep_edges(text):
    # whitespace in the source, line breaks included, is one space: only the markup makes lines
    return re.sub(r"\s+", " ", text or "")


def _list_text(element):
    try:
        number = int(element.get("start", 1))
    except ValueError:
        number = 1
    items = []
    for child in element:
        if not isinstance(child.tag, str) or child.get(SKIP_ATTRIBUTE) is not None:
            continue
        text = _tidy(_element_text(child) if child.tag != "li" else _inner_text(child))
        if not text:
            continue
        if child.tag == "li":
            text = f"{number}. {text}" if element.tag == "ol" else f"- {text}"
            number += 1
        items.append(text)
    # items of more than one line are set off by an empty line
    separator = GAP if any("\n" in item for item in items) else LINE
    return GAP + separator.join(items) + GAP


def _element_text(element):
    """The text of an element (without its tail) with its structure as line breaks: a block on its own line, a
    paragraph or a list set off by an empty line, a list item numbered ("1. ") or bulleted ("- ")."""
    if not isinstance(element.tag, str) or element.tag in HIDDEN_TAGS or element.get(SKIP_ATTRIBUTE) is not None:
        return ""
    if element.tag == "br":
        return LINE
    if element.tag in LIST_TAGS:
        return _list_text(element)
    text = _inner_text(element)
    if element.tag in PARAGRAPH_TAGS:
        return f"{GAP}{text}{GAP}"
    if element.tag in BLOCK_TAGS:
        return f"{LINE}{text}{LINE}"
    return text


def part_text(element):
    """The text of a part element for a prompt: its line structure kept (see `_element_text`), elements marked
    `data-part-skip` left out."""
    return _tidy(_element_text(element))


def html_parts(html):
    """`{"id": str | None, "texts": {name: text}}` read from `<meta name="example-id" content=...>` and from every
    element with `data-part="<name>"`. A text keeps its lines (`part_text`); elements with the same name are joined
    by an empty line; the order of `texts` is the order in the document."""
    parts = {"id": None, "texts": {}}
    document = _document(html)
    if document is None:
        return parts

    for content in document.xpath(f'//meta[@name="{ID_MARKER}"]/@content'):
        if content.strip():
            parts["id"] = content.strip()
            break

    for element in document.xpath(f"//*[@{PART_ATTRIBUTE}]"):
        name = element.get(PART_ATTRIBUTE).strip()
        if not name:
            continue
        text = part_text(element)
        parts["texts"][name] = f"{parts['texts'][name]}\n\n{text}" if name in parts["texts"] else text
    return parts


def _as_text(value):
    """The value as text, or None for a missing value (None, NaN). A whole float becomes an integer text."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def field_parts(example, part_fields, id_field):
    """The same result for a dict example (JSON, JSONL, CSV): `texts[name]` is the text of each named field and `id`
    the text of `id_field`. A missing, `None` or NaN field leaves that part out."""
    parts = {"id": None, "texts": {}}
    if not isinstance(example, dict):
        return parts

    if id_field:
        parts["id"] = _as_text(example.get(id_field))
    for name in part_fields or []:
        text = _as_text(example.get(name))
        if text is not None:
            parts["texts"][name] = text
    return parts


def config(dataset_config, warnings=None, has_fields=True):
    """The part keys of a dataset (its entry in `datasets.yml`), with defaults filled:
    `{"parts": [str], "id_field": str | None, "example_label": "example", "preview_part": str | None}`.

    A value of the wrong type is reported in `warnings` and replaced by the default. `has_fields` is False for a
    dataset whose parts come from markers or that has none: `parts` and `id_field` are then ignored with a warning.
    """

    def warn(message):
        if warnings is not None:
            warnings.append(message)

    dataset_config = dataset_config if isinstance(dataset_config, dict) else {}
    out = {"parts": [], "id_field": None, "example_label": DEFAULT_LABEL, "preview_part": None}

    for key in ("parts", "id_field"):
        if dataset_config.get(key) is not None and not has_fields:
            warn(f"{key}: ignored, this dataset class does not read parts from fields")
    if has_fields:
        parts = dataset_config.get("parts")
        if parts is not None:
            if isinstance(parts, list) and all(isinstance(name, str) and name for name in parts):
                out["parts"] = list(parts)
            else:
                warn(f"parts: must be a list of field names ({parts!r}), ignored")
        id_field = dataset_config.get("id_field")
        if id_field is not None:
            if isinstance(id_field, str) and id_field:
                out["id_field"] = id_field
            else:
                warn(f"id_field: must be a field name ({id_field!r}), ignored")

    label = dataset_config.get("example_label")
    if label is not None:
        if isinstance(label, str) and label.strip():
            out["example_label"] = label.strip()
        else:
            warn(f"example_label: must be a non-empty string ({label!r}), using {DEFAULT_LABEL!r}")

    preview = dataset_config.get("preview_part")
    if preview is not None:
        if isinstance(preview, str) and preview.strip():
            out["preview_part"] = preview.strip()
        else:
            warn(f"preview_part: must be a part name ({preview!r}), ignored")
    return out


PREVIEW_FALLBACK_CHARS = 300


def preview_text(texts, preview_part, input_text, limit=PREVIEW_FALLBACK_CHARS):
    """The short text that stands for an example in a list: the part named `preview_part` when the example has it,
    else its first part, else the first `limit` characters of the input text (`""` when there is none)."""
    texts = texts or {}
    if preview_part and texts.get(preview_part):
        return _collapse(texts[preview_part])
    for text in texts.values():
        if text:
            return _collapse(text)
    return _collapse(input_text)[:limit]


def prompt_input(example, texts, input_parts=None):
    """
    What an LLM prompt gets of an example: `(data, parts)`, the values of `{data}` and `{parts[<name>]}`.

    `texts` are the named parts of the example (`dataset.get_parts(example)["texts"]`). Without named parts, `data` is
    the example as it is and `parts` is empty. With named parts, `parts` holds the plain text of every part, and `data`
    is the plain text of the parts named in `input_parts` (None: all), in document order, each under its name as a
    heading line ("## <name>", a blank line, the text; parts separated by a blank line). A chosen part the example
    does not have is left out; an example that has none of the chosen parts raises `ValueError`.
    """
    texts = dict(texts or {})
    if not texts:
        return example, {}
    chosen = [name for name in texts if input_parts is None or name in input_parts]
    if not chosen:
        raise ValueError(
            f"the example has none of the input parts {', '.join(map(repr, input_parts))}"
            f" (its parts: {', '.join(map(repr, texts))})"
        )
    data = "\n\n".join(f"## {name}\n\n{texts[name]}" for name in chosen)
    return data, texts
