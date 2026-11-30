"""The extra Analyze tabs (`analyze_tabs`): which items enter a tab, the buckets they go to, and the counts."""

from factgenie import analysis, analyze_tabs, annotation_tables
from tests.analysis_helpers import APP, make_campaign, record

CATEGORIES = [
    {
        "name": "Missing",
        "reason_presets": [
            {"label": "Not in Seafile", "code": "NotInSeafile"},
            {"label": "Not in Top 10", "code": "NotInTop10"},
            {"label": "In Top 10", "code": "InTop10"},
            {"label": "Other"},
        ],
    },
    {"name": "Core", "reason_presets": [{"label": "Not in Seafile", "code": "NotInSeafile"}]},
]
LIST = {
    "label": "What is missing",
    "choice_groups": [
        {"label": "Top 10", "options": [{"label": "Ano", "code": None}, {"label": "Ne", "code": "NotInTop10"}]},
        {"label": "Seafile", "options": [{"label": "Ano", "code": None}, {"label": "Ne", "code": "NotInSeafile"}]},
    ],
}
OTHER_LIST = {"label": "Notes", "choice_groups": [{"label": "Kind", "options": ["A"]}]}
BUCKETS = [
    {"label": "Collection", "short": "Seafile", "description": "Not collected.", "all_of": ["NotInSeafile"]},
    {"label": "Search", "all_of": ["NotInTop10"], "any_of": ["Seafile=Ano"]},
    {"label": "Generation", "any_of": ["Top 10=Ano", "InTop10"]},
]
TAB = {"title": "RAG", "type": "buckets", "buckets": BUCKETS}
CONFIG = {"annotation_span_categories": CATEGORIES, "text_lists": [LIST, OTHER_LIST], "analyze_tabs": [TAB]}


def span(category, codes, text="span", reason=""):
    out = {"type": category, "start": 0, "text": text, "reason": reason}
    if codes:
        out["reason_presets"] = codes
    return out


def item(text, **answers):
    choices = [{"label": label.replace("_", " "), "values": [v] if v else []} for label, v in answers.items()]
    return {"id": text, "text": text, "choices": choices}


def lists(*items, label="What is missing"):
    return [{"label": label, "items": list(items), "empty_confirmed": False}]


def run(tmp_path, records, tab=None, config=None, keys=None):
    campaign = make_campaign(tmp_path, records, categories=CATEGORIES)
    tables = analysis.campaign_tables(APP, campaign)
    if keys is not None:
        tables = analysis.select_annotators(tables, keys)
    return analyze_tabs.buckets_tab(tables, config or CONFIG, tab or TAB)


def texts(result):
    return {b["label"]: [i["text"] for e in b["entries"] for i in e["items"]] for b in result["buckets"]}


def test_first_matching_bucket_wins_and_rules_combine(tmp_path):
    spans = [
        span(0, ["NotInSeafile", "NotInTop10"], "both"),  # Collection first, though Search also needs NotInTop10
        span(0, ["NotInTop10"], "top only"),  # Search needs Seafile=Ano too: rest
        span(0, ["InTop10"], "in top"),
        span(1, ["NotInSeafile"], "core"),
    ]
    result = run(tmp_path, [record(0, "a", annotations=spans)])
    assert texts(result) == {
        "Collection": ["both", "core"],
        "Search": [],
        "Generation": ["in top"],
        "Unclassified": ["top only"],
    }
    assert [b["unclassified"] for b in result["buckets"]] == [False, False, False, True]
    assert result["buckets"][0]["short"] == "Seafile" and result["buckets"][0]["description"] == "Not collected."


def test_list_items_with_default_codes_and_unanswered_items(tmp_path):
    items = [
        item("in top", Top_10="Ano"),
        item("search", Top_10="Ne", Seafile="Ano"),
        item("unanswered"),
    ]
    result = run(tmp_path, [record(0, "a", text_lists=lists(*items))])
    assert texts(result) == {
        "Collection": [],
        "Search": ["search"],
        "Generation": ["in top"],
        "Unclassified": ["unanswered"],
    }
    entry = result["buckets"][1]["entries"][0]
    assert entry["items"] == [
        {"kind": "item", "source": "What is missing", "text": "search", "detail": "Top 10: Ne · Seafile: Ano"}
    ]


def test_items_that_cannot_carry_a_code_of_the_tab_stay_out(tmp_path):
    records = [
        record(0, "a", annotations=[span(0, ["Other"], "unrelated"), span(0, [], "no presets")]),
        record(1, "a", text_lists=lists(item("note", Kind="A"), label="Notes")),
    ]
    result = run(tmp_path, records)
    assert texts(result) == {"Collection": [], "Search": [], "Generation": []}  # no Unclassified bucket
    assert result["empty"] is True


def test_span_detail_shows_preset_labels_and_the_reason(tmp_path):
    result = run(tmp_path, [record(0, "a", annotations=[span(0, ["NotInSeafile", "Other"], reason="why")])])
    assert result["buckets"][0]["entries"][0]["items"][0] == {
        "kind": "span",
        "source": "Missing",
        "text": "span",
        "detail": "Not in Seafile, Other · why",
    }


def test_categories_and_lists_narrow_the_tab(tmp_path):
    records = [
        record(0, "a", annotations=[span(0, ["NotInSeafile"], "missing"), span(1, ["NotInSeafile"], "core")]),
        record(1, "a", text_lists=lists(item("listed", Seafile="Ne"))),
    ]
    only_core = run(tmp_path, records, {**TAB, "categories": ["Core"], "lists": []})
    assert texts(only_core)["Collection"] == ["core"]
    no_spans = run(tmp_path / "b", [dict(r) for r in records], {**TAB, "categories": []})
    assert texts(no_spans)["Collection"] == ["listed"]


def test_skipped_records_are_left_out(tmp_path):
    result = run(tmp_path, [record(0, "a", annotations=[span(0, ["NotInSeafile"])], skipped=True)])
    assert result["empty"] is True and result["setups"] == []


def test_annotator_filter_and_counts_per_setup_without_a_total(tmp_path):
    records = [
        record(0, "a", annotations=[span(0, ["NotInSeafile"]), span(0, ["NotInSeafile"])], setup="s1"),
        record(1, "a", annotations=[span(0, ["NotInSeafile"])], setup="s1"),
        record(0, "b", annotations=[span(0, ["NotInSeafile"])], setup="s1"),
        record(0, "a", annotations=[span(0, ["InTop10"])], setup="s2"),
    ]
    result = run(tmp_path, records)
    assert result["setups"] == ["s1", "s2"]
    assert result["buckets"][0]["counts"] == {"s1": {"items": 4, "outputs": 2}, "s2": {"items": 0, "outputs": 0}}
    assert result["buckets"][2]["counts"] == {"s1": {"items": 0, "outputs": 0}, "s2": {"items": 1, "outputs": 1}}
    assert len(result["buckets"][0]["entries"]) == 3  # one per record

    key_a = {e["annotator_key"] for e in result["buckets"][2]["entries"]}.pop()
    filtered = run(tmp_path / "b", [dict(r, metadata=dict(r["metadata"])) for r in records], keys=[key_a])
    assert filtered["buckets"][0]["counts"]["s1"] == {"items": 3, "outputs": 2}


def test_custom_tabs_ids_types_and_warnings(tmp_path):
    campaign = make_campaign(tmp_path, [record(0, "a", annotations=[span(0, ["NotInSeafile"])])], categories=CATEGORIES)
    tables = annotation_tables.tables(campaign.dir, campaign.metadata)
    broken = {**TAB, "title": "Broken", "buckets": [{"label": "X", "all_of": ["Gone"]}]}
    config = {**CONFIG, "analyze_tabs": [{**TAB, "title": "Pie", "type": "pie"}, TAB, broken]}
    tabs = analyze_tabs.custom_tabs(tables, config)
    assert [(t["id"], t["title"]) for t in tabs] == [("custom-1", "RAG"), ("custom-2", "Broken")]
    assert tabs[0]["warnings"] == ["analyze_tabs[0].type: unknown type 'pie' (known: buckets)"]
    assert tabs[1]["warnings"] == ["analyze_tabs[2].buckets[0].all_of: unknown code 'Gone'"]
    assert analyze_tabs.custom_tabs(tables, {**CONFIG, "analyze_tabs": []}) == []
    assert analyze_tabs.custom_tabs(tables, {"annotation_span_categories": CATEGORIES}) == []


def test_every_config_type_is_computed():
    from factgenie import campaign_config

    assert set(analyze_tabs.TYPES) == set(campaign_config.ANALYZE_TAB_TYPES)
