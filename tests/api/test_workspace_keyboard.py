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


class BaselineForm(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.elements = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))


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


def test_baseline_picker_has_announced_states_and_enabled_exact_id_fallback(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        plan, attempts = prepare(client)
        path = f"/dashboard/runs/{plan.run_id}/executions/{attempts[-1].attempt_id}"
        for suffix in ("", f"?baseline_attempt_id={attempts[0].attempt_id}"):
            assert client.get(path + suffix).status_code == 401
            response = client.get(path + suffix, auth=AUTH)
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-store"
            parsed = BaselineForm(response.text).elements
            status = [attrs for _, attrs in parsed if "data-baseline-status" in attrs]
            assert len(status) == 1
            assert status[0]["id"] == "baseline-picker-status"
            assert status[0]["role"] == "status"
            assert status[0]["aria-live"] == "polite" and status[0]["aria-atomic"] == "true"
            selectors = [
                attrs
                for tag, attrs in parsed
                if tag == "select" and attrs.get("aria-label", "").startswith("Saved baseline")
            ]
            assert len(selectors) == 2
            for attrs in selectors:
                assert "disabled" in attrs
                for described in attrs["aria-describedby"].split():
                    assert sum(item.get("id") == described for _, item in parsed) == 1
            fields = {
                attrs["name"]: attrs
                for tag, attrs in parsed
                if tag == "input" and attrs.get("name", "").startswith("baseline_")
            }
            assert set(fields) == {"baseline_run_id", "baseline_attempt_id"}
            assert all("required" in attrs and "disabled" not in attrs for attrs in fields.values())
            assert fields["baseline_run_id"]["value"] == str(plan.run_id)
            assert fields["baseline_attempt_id"]["value"] == (
                str(attempts[0].attempt_id) if suffix else ""
            )
