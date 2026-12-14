import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_execution import mixed_plan
from test_execution_comparisons import attempt

from testatlas.domain.execution import ExecutionEvent, StoredArtifact
from testatlas.sandbox.retention import run
from testatlas.services.evidence_retention import EvidenceRetention, RetentionRejected
from testatlas.services.run_store import RunPlanStore

NOW = datetime.now(UTC)
OLD = NOW - timedelta(days=40)


def prepared(tmp_path):
    store = RunPlanStore(tmp_path / "runs.sqlite3")
    store.initialize_executions()
    plan = mixed_plan()
    store.save(plan)
    content = b"private-capture-do-not-print"
    artifact = StoredArtifact(
        artifact_id="a" * 32,
        relative_path=plan.tests[0].test_id + "/screenshot.png",
        media_type="image/png",
        size_bytes=len(content),
        sha256=sha256(content).hexdigest(),
    )
    result = attempt(plan).model_copy(
        update={
            "artifacts": (artifact,),
            "events": (ExecutionEvent(phase="collecting", occurred_at=OLD - timedelta(minutes=1)),),
        }
    )
    store.save_execution(result, ((artifact, content),))
    with store._connect() as db:
        db.execute(
            "UPDATE evidence_retention_clocks SET saved_at=? WHERE attempt_id=?",
            (OLD.isoformat(), str(result.attempt_id)),
        )
    return store, plan, result, artifact, content, EvidenceRetention(store, clock=lambda: NOW)


def test_purge_is_reviewed_preserves_results_and_prevents_resurrection(tmp_path):
    store, plan, result, artifact, content, service = prepared(tmp_path)
    saved = result.model_dump_json()
    proof = service.preview(result.attempt_id)
    assert proof["artifact_count"] == 1 and proof["bytes_to_remove"] == len(content)
    assert store.read_artifact(result.attempt_id, artifact.artifact_id) == content
    later = EvidenceRetention(store, clock=lambda: NOW + timedelta(seconds=1))
    assert later.preview(result.attempt_id)["proof_digest"] == proof["proof_digest"]
    audit = service.apply(result.attempt_id, proof["proof_digest"])
    assert audit["status"] == "purged" and store.artifact_purge(result.attempt_id) == audit
    assert store.read_artifact(result.attempt_id, artifact.artifact_id) is None
    assert store.get_execution(plan.run_id, result.attempt_id).model_dump_json() == saved
    assert store.list_executions(plan.run_id) == [result]
    assert store.get(plan.run_id) == plan
    with pytest.raises(ValueError, match="cannot be changed"):
        store.save_execution(result, ((artifact, content),))
    with pytest.raises(RetentionRejected, match="already_purged"):
        service.apply(result.attempt_id, proof["proof_digest"])


@pytest.mark.parametrize("days", [0, -1, 3651, True, "30"])
def test_retention_policy_is_bounded(tmp_path, days):
    store, _, result, artifact, content, service = prepared(tmp_path)
    with pytest.raises(RetentionRejected, match="days_outside"):
        service.preview(result.attempt_id, minimum_age_days=days)
    assert store.read_artifact(result.attempt_id, artifact.artifact_id) == content


@pytest.mark.parametrize(
    "change,reason",
    [
        ("running", "terminal_cleanup"),
        ("cleanup", "terminal_cleanup"),
        ("lease", "still_owned"),
        ("job", "still_owned"),
        ("legacy", "clock_unavailable"),
        ("recent", "too_recent"),
        ("future", "clock_uncertain"),
        ("naive", "clock_uncertain"),
        ("event_future", "clock_uncertain"),
        ("plan", "saved_plan"),
        ("identity", "identity_mismatch"),
        ("missing_blob", "inventory_mismatch"),
        ("extra_blob", "inventory_mismatch"),
        ("wrong_size", "inventory_mismatch"),
        ("wrong_hash", "integrity_mismatch"),
        ("duplicate_metadata", "inventory_mismatch"),
    ],
)
def test_unsafe_or_uncertain_attempts_are_never_purged(tmp_path, change, reason):
    store, _, result, artifact, content, service = prepared(tmp_path)
    identity = str(result.attempt_id)
    with store._connect() as db:
        payload = result.model_dump(mode="json")
        if change == "running":
            payload["status"] = "running"
        if change == "cleanup":
            payload["cleanup_confirmed"] = False
        if change == "identity":
            payload["attempt_id"] = str(uuid4())
        if change == "duplicate_metadata":
            payload["artifacts"] *= 2
        if change == "event_future":
            payload["events"][0]["occurred_at"] = NOW.isoformat()
        db.execute("UPDATE executions SET payload=? WHERE id=?", (json.dumps(payload), identity))
        if change == "lease":
            db.execute("INSERT INTO worker_lease VALUES (1,?)", (identity,))
        if change == "job":
            db.execute(
                "INSERT INTO execution_jobs VALUES (?,?,?,?,?,?,?,?)",
                (
                    str(uuid4()),
                    str(result.run_id),
                    result.commit_sha,
                    "0" * 64,
                    OLD.isoformat(),
                    "running",
                    identity,
                    0,
                ),
            )
        if change == "legacy":
            db.execute("DELETE FROM evidence_retention_clocks")
        stamp = {
            "recent": NOW,
            "future": NOW + timedelta(seconds=1),
            "naive": OLD.replace(tzinfo=None),
        }.get(change)
        if stamp:
            db.execute("UPDATE evidence_retention_clocks SET saved_at=?", (stamp.isoformat(),))
        if change == "plan":
            db.execute("DELETE FROM run_plans")
        if change == "missing_blob":
            db.execute("DELETE FROM evidence")
        if change == "extra_blob":
            db.execute("INSERT INTO evidence VALUES (?,?,?)", (identity, "b" * 32, b"x"))
        if change == "wrong_size":
            db.execute("UPDATE evidence SET content=?", (b"x",))
        if change == "wrong_hash":
            db.execute("UPDATE evidence SET content=?", (b"x" * len(content),))
    with pytest.raises(RetentionRejected, match=reason):
        service.preview(result.attempt_id)
    assert store.artifact_purge(result.attempt_id) is None


def test_reviewed_digest_binds_payload_policy_clock_and_inventory(tmp_path):
    store, _, result, artifact, content, service = prepared(tmp_path)
    proof = service.preview(result.attempt_id)
    for digest in (None, "bad", "0" * 64):
        with pytest.raises(RetentionRejected):
            service.apply(result.attempt_id, digest)
    with pytest.raises(RetentionRejected, match="preview_changed"):
        service.apply(result.attempt_id, proof["proof_digest"], minimum_age_days=31)
    with store._connect() as db:
        db.execute(
            "UPDATE evidence_retention_clocks SET saved_at=?",
            ((OLD + timedelta(hours=1)).isoformat(),),
        )
    with pytest.raises(RetentionRejected, match="preview_changed"):
        service.apply(result.attempt_id, proof["proof_digest"])
    assert store.read_artifact(result.attempt_id, artifact.artifact_id) == content


def test_audit_failure_rolls_back_blob_deletion_and_competing_purges_do_not_replay(tmp_path):
    store, _, result, artifact, content, service = prepared(tmp_path)
    proof = service.preview(result.attempt_id)
    with store._connect() as db:
        db.execute(
            "CREATE TRIGGER reject_purge BEFORE INSERT ON evidence_purges "
            "BEGIN SELECT RAISE(ABORT, 'test'); END"
        )
    with pytest.raises(sqlite3.IntegrityError):
        service.apply(result.attempt_id, proof["proof_digest"])
    assert store.read_artifact(result.attempt_id, artifact.artifact_id) == content
    assert store.artifact_purge(result.attempt_id) is None
    with store._connect() as db:
        db.execute("DROP TRIGGER reject_purge")

    def apply():
        try:
            return service.apply(result.attempt_id, proof["proof_digest"])["status"]
        except RetentionRejected:
            return "blocked"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: apply(), range(2))) == ["blocked", "purged"]


def test_cli_defaults_to_preview_and_does_not_print_captures(tmp_path, capsys):
    store, _, result, artifact, content, _ = prepared(tmp_path)
    args = SimpleNamespace(
        database=store.path,
        attempt_id=result.attempt_id,
        minimum_age_days=30,
        apply=False,
        expected_digest=None,
    )
    assert run(args) == 0
    proof = json.loads(capsys.readouterr().out)
    assert store.read_artifact(result.attempt_id, artifact.artifact_id) == content
    args.apply = True
    assert run(args) == 1
    assert "reviewed_digest_required" in capsys.readouterr().out
    args.expected_digest = proof["proof_digest"]
    assert run(args) == 0
    output = capsys.readouterr().out
    assert content.decode() not in output and json.loads(output)["status"] == "purged"
    args.database = tmp_path / "absent.sqlite3"
    assert run(args) == 1 and not args.database.exists()


def test_age_boundary_and_unknown_execution_are_explicit(tmp_path):
    store, _, result, _, _, service = prepared(tmp_path)
    with store._connect() as db:
        db.execute(
            "UPDATE evidence_retention_clocks SET saved_at=?",
            ((NOW - timedelta(days=30)).isoformat(),),
        )
    assert service.preview(result.attempt_id)["status"] == "eligible"
    with pytest.raises(RetentionRejected, match="execution_not_found"):
        service.preview(uuid4())


def test_purge_leaves_other_attempts_intact_and_legacy_migration_fails_closed(tmp_path):
    store, _, result, artifact, content, service = prepared(tmp_path)
    second = result.model_copy(update={"attempt_id": uuid4()})
    store.save_execution(second, ((artifact, content),))
    proof = service.preview(result.attempt_id)
    service.apply(result.attempt_id, proof["proof_digest"])
    assert store.read_artifact(second.attempt_id, artifact.artifact_id) == content
    assert store.artifact_purge(second.attempt_id) is None
    with store._connect() as db:
        db.execute(
            "DELETE FROM evidence_retention_clocks WHERE attempt_id=?", (str(second.attempt_id),)
        )
    store.initialize_executions()
    with pytest.raises(RetentionRejected, match="clock_unavailable"):
        service.preview(second.attempt_id)


def test_cli_masks_corrupt_clock_errors_and_fresh_save_invalidates_old_review(tmp_path, capsys):
    store, _, result, artifact, content, service = prepared(tmp_path)
    proof = service.preview(result.attempt_id)
    store.save_execution(result)
    service = EvidenceRetention(store, clock=lambda: datetime.now(UTC) + timedelta(seconds=1))
    with pytest.raises(RetentionRejected, match="too_recent"):
        service.apply(result.attempt_id, proof["proof_digest"])
    with store._connect() as db:
        db.execute("UPDATE evidence_retention_clocks SET saved_at='private-invalid-date'")
    args = SimpleNamespace(
        database=store.path,
        attempt_id=result.attempt_id,
        minimum_age_days=30,
        apply=False,
        expected_digest=None,
    )
    assert run(args) == 1
    output = capsys.readouterr().out
    assert "retention_not_verified" in output and "private-invalid-date" not in output
    assert store.read_artifact(result.attempt_id, artifact.artifact_id) == content
