"""Recovery of controlled execution evidence; never activate a deployed database."""

import json
import subprocess
import sys
from datetime import UTC, datetime
from hashlib import sha256

ORIGINAL_KEY = "controlled-recovery-original-" + "a" * 40
ROTATED_KEY = "controlled-recovery-rotated-" + "b" * 40


def prepare_fixture(client, scenarios, probe):
    attempt = scenarios[-1]["execution"]
    artifact = attempt["artifacts"][0]
    path = (
        f"/api/v1/runs/{attempt['run_id']}/executions/{attempt['attempt_id']}/artifacts/"
        + artifact["artifact_id"]
    )
    response = client.post(path + "/link", json={"lifetime_seconds": 300})
    probe.check("recovery_original_link_issued", response.status_code == 200)
    issued = response.json()
    probe.check(
        "recovery_link_uses_fragment",
        issued["download_url"].startswith("/evidence-download#grant="),
    )
    token = issued["download_url"].split("#grant=", 1)[1]
    response = client.post(
        "/api/v1/evidence-downloads", auth=None, headers={"Authorization": "Bearer " + token}
    )
    probe.check(
        "recovery_original_link_works",
        response.status_code == 200 and sha256(response.content).hexdigest() == artifact["sha256"],
    )
    plan = scenarios[0]["plan"]
    response = client.post("/api/v1/runs/" + plan["run_id"] + "/jobs")
    probe.check("recovery_pending_job_saved", response.status_code == 202)
    pending = response.json()
    probe.check(
        "recovery_job_has_no_attempt",
        pending["status"] == "queued" and pending["attempt_id"] is None,
    )
    # This context is ephemeral: no bearer, issued URL or signing key enters the report.
    return {
        "token": token,
        "expires_at": issued["expires_at"],
        "artifact_path": path,
        "artifact_sha256": artifact["sha256"],
        "link_id": issued["link_id"],
        "pending_job": pending,
    }


def verify_recovery(database, scenarios, fixture, helper, probe, work, serve):
    import httpx

    from testatlas.config import Settings
    from testatlas.main import create_app

    backup, restored = work / "executed-snapshot.sqlite3", work / "recovered.sqlite3"
    original_sha = sha256(database.read_bytes()).hexdigest()

    def cli(check, *arguments):
        probe.phase(check)
        process = subprocess.run(
            [sys.executable, "-I", "-m", "testatlas.backup", *arguments],
            cwd=work,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        probe.check(check, process.returncode == 0 and not process.stderr)
        return json.loads(process.stdout)

    # Both API contexts and all consumers have already shut down before this point.
    created = cli(
        "executed_snapshot_created",
        "create",
        "--database",
        str(database),
        "--output",
        str(backup),
        "--workers-stopped",
    )
    checked = cli("executed_snapshot_verified", "verify", "--database", str(backup))
    expected_files = sum(len(item["execution"]["artifacts"]) for item in scenarios)
    probe.check(
        "executed_snapshot_contents",
        created["status"] == "created"
        and checked["status"] == "verified"
        and created["sha256"] == checked["sha256"]
        and checked["counts"]["executions"] == len(scenarios)
        and checked["counts"]["evidence"] == expected_files
        and checked["counts"]["artifact_links"] == 1
        and checked["pending_jobs"] == 1
        and checked["held_worker_slots"] == 0
        and checked["active_attempts"] == 0
        and checked["unconfirmed_cleanup"] == 0
        and checked["requires_operator_review"],
    )
    recovered = cli(
        "executed_snapshot_restored",
        "restore",
        "--database",
        str(backup),
        "--output",
        str(restored),
        "--expected-sha256",
        checked["sha256"],
        "--workers-stopped",
    )
    restored_check = cli("recovered_snapshot_verified", "verify", "--database", str(restored))
    probe.check(
        "recovery_requires_review",
        recovered["status"] == "restored"
        and recovered["requires_operator_review"]
        and restored_check["sha256"] == recovered["sha256"]
        and restored_check["counts"] == checked["counts"]
        and restored_check["pending_jobs"] == 1,
    )
    probe.check(
        "recovery_files_private",
        not (backup.stat().st_mode & 0o077) and not (restored.stat().st_mode & 0o077),
    )

    network_calls = []

    def reject(request):
        network_calls.append(request.url.host)
        return httpx.Response(503)

    app = create_app(
        settings=Settings(
            _env_file=None,
            run_access_token=helper.OWNER[1],
            run_database_path=restored,
            artifact_link_secret=ROTATED_KEY,
        ),
        github_transport=httpx.MockTransport(reject),
    )
    verified_files = 0
    with (
        serve(app, probe, label="recovered_http") as base,
        httpx.Client(base_url=base, auth=helper.OWNER, trust_env=False, timeout=20) as client,
    ):
        probe.check(
            "recovered_api_has_no_worker_backend", app.state.execution_service.backend is None
        )
        probe.check(
            "recovered_owner_authentication",
            client.get("/dashboard/runs", auth=None).status_code == 401,
        )
        for item in scenarios:
            name, attempt = item["scenario"], item["execution"]
            root = "/api/v1/runs/" + attempt["run_id"]
            selected = root + "/executions/" + attempt["attempt_id"]
            response = client.get(root + "/executions/latest")
            probe.check(
                name + "_recovered_execution",
                response.status_code == 200 and response.json() == attempt,
            )
            response = client.get(root + "/jobs/" + item["job"]["job_id"])
            probe.check(
                name + "_recovered_completed_job",
                response.status_code == 200 and response.json() == item["job"],
            )
            response = client.get(selected + "/explanation")
            probe.check(
                name + "_recovered_explanation",
                response.status_code == 200
                and response.json()["report"]["digest"] == item["explanation"]["digest"],
            )
            page = client.get(
                "/dashboard/runs/" + attempt["run_id"] + "/executions/" + attempt["attempt_id"]
            )
            probe.check(
                name + "_recovered_dashboard",
                page.status_code == 200
                and "data-evidence-inventory" in page.text
                and attempt["attempt_id"] in page.text,
            )
            for artifact in attempt["artifacts"]:
                path = selected + "/artifacts/" + artifact["artifact_id"]
                response = client.get(path)
                probe.check(
                    name + "_recovered_artifact_" + artifact["artifact_id"],
                    response.status_code == 200
                    and len(response.content) == artifact["size_bytes"]
                    and sha256(response.content).hexdigest() == artifact["sha256"]
                    and client.get(path, auth=None).status_code == 401,
                )
                verified_files += 1
        pending = fixture["pending_job"]
        response = client.get(f"/api/v1/runs/{pending['run_id']}/jobs/{pending['job_id']}")
        probe.check(
            "recovered_pending_job_not_replayed",
            response.status_code == 200 and response.json() == pending,
        )
        status = client.get("/api/v1/runs/queue/status").json()
        probe.check(
            "recovered_queue_stays_inactive",
            status["queued_jobs"] == 1
            and status["running_jobs"] == 0
            and status["worker_slot"] == "free",
        )
        probe.check(
            "original_link_still_unexpired",
            datetime.now(UTC) < datetime.fromisoformat(fixture["expires_at"]),
        )
        history = client.get(fixture["artifact_path"] + "/links")
        probe.check(
            "recovered_original_link_metadata_preserved",
            history.status_code == 200
            and any(
                link["link_id"] == fixture["link_id"]
                and link["status"] == "active"
                and link["revoked_at"] is None
                for link in history.json()["links"]
            ),
        )
        response = client.post(
            "/api/v1/evidence-downloads",
            auth=None,
            headers={"Authorization": "Bearer " + fixture["token"]},
        )
        probe.check("rotated_key_rejects_original_link", response.status_code == 401)
        owner = client.get(fixture["artifact_path"])
        probe.check(
            "rotation_keeps_owner_download",
            owner.status_code == 200
            and sha256(owner.content).hexdigest() == fixture["artifact_sha256"],
        )
        issued = client.post(fixture["artifact_path"] + "/link", json={"lifetime_seconds": 300})
        probe.check("rotated_key_issues_new_link", issued.status_code == 200)
        fresh = issued.json()["download_url"].split("#grant=", 1)[1]
        response = client.post(
            "/api/v1/evidence-downloads", auth=None, headers={"Authorization": "Bearer " + fresh}
        )
        probe.check(
            "rotated_key_new_link_works",
            fresh != fixture["token"]
            and response.status_code == 200
            and sha256(response.content).hexdigest() == fixture["artifact_sha256"],
        )
    probe.check("recovery_never_fetches_repository", network_calls == [])
    probe.check(
        "recovery_preserves_original_and_snapshot",
        sha256(database.read_bytes()).hexdigest() == original_sha
        and sha256(backup.read_bytes()).hexdigest() == checked["sha256"],
    )
    return {
        "snapshot_sha256": checked["sha256"],
        "restored_initial_sha256": recovered["sha256"],
        "snapshot_counts": checked["counts"],
        "requires_operator_review": True,
        "pending_jobs_preserved": 1,
        "pending_job_replayed": False,
        "verified_restored_artifacts": verified_files,
        "unexpired_old_link_rejected": True,
        "rotated_key_new_link_verified": True,
        "original_and_snapshot_unchanged": True,
    }
