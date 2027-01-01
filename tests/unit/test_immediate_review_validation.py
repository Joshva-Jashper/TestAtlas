"""Exercise the browser's shared protocol validator with malformed worker metadata."""

import json
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest


@pytest.mark.parametrize(
    "change",
    [
        None,
        {"flag": "enabled", "value": "false"},
        {"flag": "backend_configured", "value": 1},
        {"flag": "supports_credentials", "value": None},
        {"field": "latest_status", "value": "running"},
        {"field": "latest_status", "value": "unknown"},
        {"field": "latest_attempt_id", "value": str(uuid4())},
        {"field": "repository_access", "value": "private"},
        {"field": "test_count", "value": 2},
        {"field": "named_secrets", "value": ["password"]},
        {"field": "api_bearer_tests", "value": ["a" * 24]},
        {"field": "plan_sha256", "value": "bad"},
        {"field": "plan_sha256", "value": ["f" * 64]},
        {"field": "commit_sha", "value": "b" * 40},
    ],
)
def test_worker_review_requires_strict_flags_and_consistent_scope(change):
    plan = {
        "run_id": str(uuid4()),
        "inventory": {"commit_sha": "a" * 40},
        "suite_kind": "smoke",
        "tests": [{"test_id": "a" * 24, "kind": "ui", "requires_bearer": False, "ui_flow": None}],
    }
    status = {"enabled": True, "backend_configured": True, "supports_credentials": True}
    review = {
        "run_id": plan["run_id"],
        "commit_sha": "a" * 40,
        "repository_access": "public",
        "suite_kind": "smoke",
        "test_count": 1,
        "plan_sha256": "f" * 64,
        "latest_attempt_id": None,
        "latest_status": None,
        "named_secrets": [],
        "api_bearer_tests": [],
    }
    if change:
        (status if "flag" in change else review)[change.get("flag", change.get("field"))] = change[
            "value"
        ]
    script = """import {validWorkerReview} from './frontend/immediate-execution.js';
const [p,s,r]=JSON.parse(process.argv[1]);
console.log(validWorkerReview(p,s,r));"""
    result = subprocess.run(
        ["node", "--input-type=module", "-e", script, json.dumps([plan, status, review])],
        cwd=Path(__file__).parents[2],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == ("true" if change is None else "false")


def test_valid_running_named_and_bearer_metadata_remains_usable():
    script = """
import {validWorkerReview as valid} from './frontend/immediate-execution.js';
const id='00000000-0000-0000-0000-000000000001', test='a'.repeat(24);
const p={run_id:id,inventory:{commit_sha:'a'.repeat(40)},suite_kind:'contract',
 tests:[{test_id:test,kind:'ui',requires_bearer:false,ui_flow:null}]};
const s={enabled:true,backend_configured:true,supports_credentials:true};
const r={run_id:id,commit_sha:p.inventory.commit_sha,repository_access:'public',
 suite_kind:'contract',test_count:1,plan_sha256:'f'.repeat(64),
 latest_attempt_id:id,latest_status:'running',named_secrets:[],api_bearer_tests:[]};
console.log(valid(p,s,r));
r.latest_status='succeeded'; console.log(valid(p,s,r));
r.latest_attempt_id=[id]; console.log(valid(p,s,r)); r.latest_attempt_id=id;
p.tests[0].ui_flow={actions:[{secret_ref:'login_name'}]};
r.named_secrets=['login_name']; console.log(valid(p,s,r));
p.tests[0].ui_flow=null; p.tests[0].kind='api'; p.tests[0].requires_bearer=true;
r.named_secrets=[]; r.api_bearer_tests=[test]; console.log(valid(p,s,r));
"""
    result = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=Path(__file__).parents[2],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.splitlines() == ["true", "true", "false", "true", "true"]
