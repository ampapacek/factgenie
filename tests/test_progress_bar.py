from pathlib import Path

import jinja2

TEMPLATE_DIR = Path(__file__).parent.parent / "factgenie" / "templates"


def render_progress_bar(stats):
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(TEMPLATE_DIR)))
    campaign = {"metadata": {"id": "c"}, "stats": stats}
    return env.get_template("include/progress_bar_crowdsourcing.html").render(campaign=campaign, campaign_id="c")


def test_progress_bar_of_an_empty_campaign_has_zero_width():
    html = render_progress_bar({"total": 0, "finished": 0, "assigned": 0, "free": 0})
    assert html.count("width: 0%") == 2


def test_progress_bar_shows_the_share_of_batches():
    html = render_progress_bar({"total": 4, "finished": 1, "assigned": 2, "free": 1})
    assert "width: 25.0%" in html
    assert "width: 50.0%" in html
