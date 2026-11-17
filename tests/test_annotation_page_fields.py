"""Tests of the generated fields of the annotation page and of link_static_files (no app)."""

import re

from jinja2 import Template

from factgenie.crowdsourcing import (
    generate_options,
    generate_sliders,
    generate_text_fields,
)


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


def test_link_static_files_adds_prefix():
    from factgenie.crowdsourcing import link_static_files

    html = "<img src=\"/static/img/a.png\"><a href='/static/x.pdf'>x</a>"
    assert link_static_files(html, "/pref") == "<img src=\"/pref/static/img/a.png\"><a href='/pref/static/x.pdf'>x</a>"


def test_link_static_files_leaves_other_text():
    from factgenie.crowdsourcing import link_static_files

    html = '<img src="https://e.org/static/a.png"><img src="/other/static/a.png"><img src="static/a.png"><p>see /static/a.png</p>'
    assert link_static_files(html, "/pref") == html


def test_page_with_markdown_image_gets_prefix_after_jinja(tmp_path, monkeypatch):
    import factgenie.crowdsourcing as cs

    monkeypatch.setattr(cs, "CAMPAIGN_DIR", str(tmp_path))
    cs.create_crowdsourcing_page(
        "c1", {"annotator_instructions": '![g](/static/img/a.png)\n\n<img src="/static/img/b.png">'}
    )
    page = (tmp_path / "c1" / "pages" / "annotate.html").read_text()
    # the full page extends a layout, so render only the image tags as Jinja does at request time
    rendered = Template("".join(re.findall(r"<img[^>]*>", page))).render(host_prefix="/pref")
    assert "/pref/static/img/a.png" in rendered
    assert "/pref/static/img/b.png" in rendered
