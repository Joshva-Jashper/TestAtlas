import base64
import hashlib
import io
import json
import zipfile

import httpx
import pytest
from fastapi.testclient import TestClient
from test_source_plans import AUTH, app, prepare, source_handler

HTML = b"<html><body><label>Name<input></label><button>Save</button></body></html>"


@pytest.mark.parametrize(
    "html,action",
    [
        (HTML, "fill"),
        (
            b'<form><label>Name<input></label><label>Email<input type="email"></label>'
            b"<button>Save</button></form>",
            "form",
        ),
        (b'<label>Updates<input type="checkbox" value="not-copied"></label>', "check"),
        (
            b'<label for="country">Country</label><select id="country">'
            b'<option value="">Choose</option>'
            b'<option value="in">India</option></select>',
            "select_option",
        ),
    ],
)
def test_html_discovery_to_reviewed_executable_run_without_manifest(
    tmp_path, monkeypatch, html, action
):
    import test_source_plans

    def handler(request):
        if "/git/trees/" in request.url.path:
            data = source_handler(request).json()
            data["tree"].append({"path": "index.html", "mode": "100644", "type": "blob"})
            return httpx.Response(200, json=data)
        if request.url.path.endswith("/contents/index.html"):
            assert request.url.params["ref"] == "a" * 40
            return httpx.Response(
                200,
                json={
                    "type": "file",
                    "path": "index.html",
                    "encoding": "base64",
                    "content": base64.b64encode(html).decode(),
                    "sha": hashlib.sha1(
                        b"blob " + str(len(html)).encode() + b"\0" + html, usedforsecurity=False
                    ).hexdigest(),
                },
            )
        return source_handler(request)

    monkeypatch.setattr(test_source_plans, "source_handler", handler)
    with TestClient(app(tmp_path)) as client:
        root, analysis = prepare(client)
        assert (
            "index.html" in analysis.selected_files
            and "testatlas.ui.json" not in analysis.selected_files
        )
        proposal = next(
            p
            for p in client.get(root + "/candidates", auth=AUTH).json()["proposals"]
            if p["expectation_basis"] == "assumption"
        )
        assert proposal["kind"] == "browser" and not proposal["expectation_evidence"]
        preview = client.get(root + "/compilation", auth=AUTH).json()
        selected = next(c for c in preview["cases"] if c["case_id"] == proposal["case_id"])
        assert selected["supported"]
        flow = selected["test"]["ui_flow"]
        if action == "form":
            assert len(flow["steps"]) == 6 and flow["steps"][0]["action"] == "fill"
        else:
            assert (flow["steps"][1] if action == "check" else flow["actions"][0])[
                "action"
            ] == action
        page = client.get(root.replace("/api/v1", "/dashboard"), auth=AUTH)
        assert "Inferred input tests use assumptions" in page.text
        assert "(assumption)" in page.text
        body = {
            "analysis_id": preview["analysis_id"],
            "proposal_digest": preview["proposal_digest"],
            "case_ids": [proposal["case_id"]],
            "reviewed": True,
        }
        result = client.post(root + "/compile", json=body, auth=AUTH)
        assert result.status_code == 201, result.text
        run = result.json()
        assert (
            run["suite_kind"] == "interaction"
            and run["tests"][0]["expectation_basis"] == "assumption"
        )
        assert run["tests"][0]["provenance"]["source_path"] == "index.html"
        compiled_flow = run["tests"][0]["ui_flow"]
        if action == "check":
            assert len(compiled_flow["steps"]) == 5
            assert compiled_flow["steps"][0]["checked"] is False
            assert compiled_flow["steps"][-1]["checked"] is False
            assert "not-copied" not in json.dumps(compiled_flow)
        elif action == "form":
            assert len(compiled_flow["steps"]) == 6
            assert all(step.get("action") != "click" for step in compiled_flow["steps"])
        else:
            assert len(compiled_flow["actions"]) == 1  # No inferred submit click.
        bundle = client.get(f"/api/v1/runs/{run['run_id']}/bundle", auth=AUTH)
        with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
            assert json.loads(archive.read("plan.json"))["suite_kind"] == "interaction"
        assert "interaction tests" in client.get("/dashboard/runs", auth=AUTH).text
