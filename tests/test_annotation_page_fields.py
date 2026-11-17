"""Tests of the generated fields of the annotation page and of link_static_files (no app)."""

import re

from jinja2 import Template

from factgenie.crowdsourcing import generate_options, generate_sliders, generate_text_fields


def _label_fors_match_ids(html):
    fors = re.findall(r'<label for="([^"]+)"', html)
    ids = set(re.findall(r'id="([^"]+)"', html))
    assert fors
    for f in fors:
        assert f in ids, f


def test_text_fields_are_textareas_with_matching_label():
    html = generate_text_fields(["Comment", "Other"])
    assert html.count("<textarea") == 2
    assert "<input" not in html
    assert 'class="form-control textbox-crowdsourcing"' in html
    _label_fors_match_ids(html)


def test_option_and_slider_labels_match_ids():
    _label_fors_match_ids(generate_options([{"label": "Q", "values": ["a", "b"]}]))
    _label_fors_match_ids(generate_sliders([{"label": "S", "min": 1, "max": 5, "step": 1}]))
