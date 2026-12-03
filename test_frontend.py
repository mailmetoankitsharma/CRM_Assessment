"""Step 12: the frontend is served by the same app and the API is still protected."""
import re
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent / "static"
INDEX = STATIC / "index.html"


def html():
    return INDEX.read_text(encoding="utf-8")


def local_assets():
    """Every src/href in index.html that points at a file inside static/."""
    refs = re.findall(r'(?:src|href)="([^"]+)"', html())
    return [r for r in refs if not r.startswith(("http://", "https://", "data:", "#"))]


def test_health_is_json(client):
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_root_serves_the_app(client):
    res = client.get("/")
    assert res.status_code == 200
    assert "text/html" in res.headers["content-type"]
    assert "Lead CRM" in res.text


@pytest.mark.parametrize("asset", local_assets())
def test_every_asset_is_served(client, asset):
    res = client.get("/" + asset.lstrip("/"))
    assert res.status_code == 200, asset + " is missing from static/"
    assert len(res.content) > 0, asset + " is empty"


def test_page_scripts_are_wired_in_order(client):
    order = re.findall(r'<script src="js/(?:pages/)?([a-z-]+\.js)"', html())
    assert order == ["shader.js", "api.js", "ui.js", "common.js", "leads.js", "lead-detail.js",
                     "dashboard.js", "reports.js", "logs.js", "notifications.js", "app.js"]


def test_chartjs_is_loaded_before_the_pages(client):
    src = html()
    assert src.index("Chart.js/4.4.1/chart.umd.min.js") < src.index('src="js/pages/leads.js"')
    assert src.index('src="js/pages/notifications.js"') < src.index('src="js/app.js"')


def test_api_routes_are_not_shadowed_by_static_files(client):
    assert client.get("/leads").status_code == 401
    assert client.get("/dashboard").status_code == 401
    assert client.get("/notifications").status_code == 401
    assert client.get("/docs").status_code == 200


def test_unknown_asset_is_a_404_not_the_app(client):
    res = client.get("/js/pages/does-not-exist.js")
    assert res.status_code == 404
