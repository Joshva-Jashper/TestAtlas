from html.parser import HTMLParser

from fastapi.testclient import TestClient
from test_execution_comparisons_api import prepare
from test_runs import AUTH, make_app


class Landmarks(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.mains, self.regions = [], []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "main":
            self.mains.append(attrs)
        if tag == "div" and "table-scroll" in attrs.get("class", "").split():
            self.regions.append(attrs)


def test_workspace_tables_have_named_keyboard_regions_and_skip_target(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        plan, attempts = prepare(client)
        root = f"/dashboard/runs/{plan.run_id}"
        client.post(f"/api/v1/runs/{plan.run_id}/jobs", auth=AUTH)
        pages = (
            ("/dashboard/runs", {"Saved run plans"}),
            (root, {"Repository module inventory", "UI and API module results"}),
            ("/dashboard/workers", {"Active execution requests"}),
            (
                f"{root}/executions/{attempts[-1].attempt_id}?baseline_attempt_id={attempts[0].attempt_id}",
                {"Selected execution results", "Observed execution changes"},
            ),
            ("/dashboard/storage", set()),
            ("/dashboard/guide", set()),
        )
        for path, expected in pages:
            assert client.get(path).status_code == 401
            response = client.get(path, auth=AUTH)
            assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
            parsed = Landmarks(response.text)
            assert len(parsed.mains) == 1
            assert parsed.mains[0]["id"] == "workspace-content"
            assert parsed.mains[0]["tabindex"] == "-1"
            assert {item["aria-label"] for item in parsed.regions} == expected
            assert all(
                item["tabindex"] == "0" and item["role"] == "region" for item in parsed.regions
            )
            assert response.text.count("<caption") == len(parsed.regions)
        assert "Reloading clears request-only inputs" in client.get(root, auth=AUTH).text
