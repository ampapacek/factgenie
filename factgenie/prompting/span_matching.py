"""Locate the quote of an LLM annotation in the annotated text."""

import logging
import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

from fast_edit_distance import edit_distance

logger = logging.getLogger("factgenie")

MIN_FUZZY_LENGTH = 12
MAX_EDIT_RATIO = 0.08
MAX_EDITS = 4

MODES = ("exact", "normalized", "fuzzy")


@dataclass(frozen=True)
class Match:
    start: int
    end: int
    how: Literal["exact", "normalized", "fuzzy"]


def locate(
    text: str,
    quote: str,
    occurrence: int | None = None,
    granularity: str = "words",
    mode: str = "exact",
) -> Match | None:
    """Find `quote` in `text`; return offsets into `text` or None.

    Steps are tried in order and only when the previous one found nothing:
    exact (case-insensitive, word boundaries in word mode), normalized (case,
    diacritics, punctuation and whitespace runs ignored) and fuzzy (small edit
    distance, only for long quotes and only if one candidate is clearly best).
    `mode` is the highest step allowed. In word mode the result is widened to
    whole words.
    """
    if mode not in MODES:
        raise ValueError(f"Unknown span matching mode: {mode!r}")
    quote = quote.strip()
    if not text or not quote:
        return None

    steps = (_exact, _normalized, _fuzzy)[: MODES.index(mode) + 1]
    for step, how in zip(steps, MODES):
        found = step(text, quote, occurrence, granularity)
        if found is not None:
            start, end = found
            if granularity == "words":
                start, end = _widen_to_words(text, start, end)
            return Match(start, end, how)
    return None


def _pick(items: list, occurrence: int | None):
    """Pick the item at `occurrence`; an invalid index falls back to the first."""
    if not items:
        return None
    if occurrence is None:
        return items[0]
    if 0 <= occurrence < len(items):
        return items[occurrence]
    logger.warning(f"Invalid occurrence index {occurrence}. Using first occurrence.")
    return items[0]


def _exact(text, quote, occurrence, granularity):
    pattern = re.escape(quote)
    if granularity == "words":
        if quote[0].isalnum():
            pattern = r"\b" + pattern
        if quote[-1].isalnum():
            pattern += r"\b"
    # The lookahead lets occurrences overlap.
    matches = list(re.finditer(f"(?=({pattern}))", text, re.IGNORECASE))
    match = _pick(matches, occurrence)
    if match is None:
        return None
    return match.start(), match.start() + len(match.group(1))


def _normalize(text: str) -> tuple[str, list[int]]:
    """Lowercase, strip diacritics and punctuation, collapse whitespace.

    Returns the normalized string and, for each of its characters, the offset
    of the originating character in `text`.
    """
    chars: list[str] = []
    origin: list[int] = []
    for i, char in enumerate(text):
        produced = []
        for part in unicodedata.normalize("NFKD", char):
            if unicodedata.combining(part):
                continue
            produced.extend(c for c in part.casefold() if c.isalnum())
        if not produced:
            produced = [" "]
        for part in produced:
            if part == " " and (not chars or chars[-1] == " "):
                continue
            chars.append(part)
            origin.append(i)
    while chars and chars[-1] == " ":
        chars.pop()
        origin.pop()
    return "".join(chars), origin


def _to_original(origin, norm_start, norm_end):
    return origin[norm_start], origin[norm_end - 1] + 1


def _normalized(text, quote, occurrence, granularity):
    norm_text, origin = _normalize(text)
    norm_quote, _ = _normalize(quote)
    if not norm_text or not norm_quote:
        return None

    positions = []
    pos = norm_text.find(norm_quote)
    while pos != -1:
        end = pos + len(norm_quote)
        at_word_start = pos == 0 or norm_text[pos - 1] == " "
        at_word_end = end == len(norm_text) or norm_text[end] == " "
        if granularity != "words" or (at_word_start and at_word_end):
            positions.append(pos)
        pos = norm_text.find(norm_quote, pos + 1)

    pos = _pick(positions, occurrence)
    if pos is None:
        return None
    return _to_original(origin, pos, pos + len(norm_quote))


def _fuzzy(text, quote, occurrence, granularity):
    norm_text, origin = _normalize(text)
    norm_quote, _ = _normalize(quote)
    if len(norm_quote) < MIN_FUZZY_LENGTH or not norm_text:
        return None

    max_edits = min(MAX_EDITS, max(1, round(len(norm_quote) * MAX_EDIT_RATIO)))
    min_len = len(norm_quote) - max_edits
    max_len = len(norm_quote) + max_edits

    # Candidates start and end at word boundaries of the normalized text.
    candidates = []  # (distance, start, end)
    for start in range(len(norm_text)):
        if norm_text[start] == " " or (start > 0 and norm_text[start - 1] != " "):
            continue
        for end in range(start + min_len, min(max_len, len(norm_text) - start) + start + 1):
            if end < len(norm_text) and norm_text[end] != " ":
                continue
            distance = edit_distance(norm_quote, norm_text[start:end])
            if distance <= max_edits:
                candidates.append((distance, start, end))
    if not candidates:
        return None

    best = min(c[0] for c in candidates)
    # Overlapping candidates with the best distance are one place in the text.
    places = []
    for _, start, end in sorted(c for c in candidates if c[0] == best):
        if places and start < places[-1][1]:
            continue
        places.append((start, end))

    if len(places) > 1 and occurrence is None:
        return None  # several equally good places: do not guess
    place = _pick(places, occurrence)
    return _to_original(origin, *place)


def _widen_to_words(text: str, start: int, end: int) -> tuple[int, int]:
    while start > 0 and text[start - 1].isalnum() and text[start].isalnum():
        start -= 1
    while end < len(text) and text[end - 1].isalnum() and text[end].isalnum():
        end += 1
    return start, end
