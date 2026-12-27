"""Preview and explicitly apply offline, exact-attempt cleanup; never kill a live container."""

import argparse
import asyncio
import json
import re
from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID

import psycopg

from testatlas.config import Settings
from testatlas.sandbox.process import DockerCLI, ProcessLimit
from testatlas.services.reconciliation import ReconciliationRejected, ReconciliationStore
from testatlas.services.tenant_runtime import build_workspace_store


class Reconciler:
    def __init__(self, store, cli=None, *, clock=None):
        self.store = ReconciliationStore(store)
        self.cli = cli or DockerCLI()
        self.clock = clock or (lambda: datetime.now(UTC))

    async def checked(self, *args):
        result = await self.cli.call(*args, deadline_seconds=15, output_limit=128 * 1024)
        if result.code:
            raise ReconciliationRejected("docker_verification_failed")
        return result.stdout

    async def inventory(self, attempt_id):
        filters = [f"label=testatlas.attempt={attempt_id}"] + [
            f"name=^/testatlas-{kind}-{attempt_id.hex}$" for kind in ("setup", "tests")
        ]
        ids = set()
        for selector in filters:
            data = await self.checked(
                "container", "ls", "--all", "--no-trunc", "--quiet", "--filter", selector
            )
            try:
                found = data.decode("ascii").splitlines()
            except UnicodeError:
                raise ReconciliationRejected("container_inventory_rejected") from None
            if any(not re.fullmatch(r"[0-9a-f]{64}", value) for value in found):
                raise ReconciliationRejected("container_inventory_rejected")
            ids.update(found)
        if len(ids) > 2:
            raise ReconciliationRejected("unexpected_attempt_containers")
        return sorted(ids)

    async def inspect(self, attempt_id):
        target = self.store.target(attempt_id)
        now = self.clock()
        try:
            if now < datetime.fromisoformat(target["not_before"]):
                raise ReconciliationRejected("attempt_deadline_not_expired")
            with self.store.store._connect() as db:
                contacts = db.execute(
                    "SELECT last_seen FROM queue_worker_contacts WHERE stopped=0"
                ).fetchall()
            if any(
                (now - datetime.fromisoformat(row[0])).total_seconds() <= 15 for row in contacts
            ):
                raise ReconciliationRejected("worker_contact_still_recent")
            daemon_id = (await self.checked("info", "--format", "{{.ID}}")).decode("ascii").strip()
            if daemon_id != target["daemon_id"]:
                raise ReconciliationRejected("recovery_daemon_mismatch")
            ids = await self.inventory(attempt_id)
            observed = []
            for container_id in ids:
                data = json.loads(await self.checked("container", "inspect", container_id))
                if not isinstance(data, list) or len(data) != 1:
                    raise ReconciliationRejected("container_metadata_rejected")
                item = data[0]
                labels = item["Config"]["Labels"]
                kind = labels["testatlas.kind"]
                suffix = {"setup": "setup", "runner": "tests"}.get(kind)
                state = item["State"]
                if (
                    suffix is None
                    or item["Id"] != container_id
                    or item["Name"] != f"/testatlas-{suffix}-{attempt_id.hex}"
                    or labels["testatlas.attempt"] != str(attempt_id)
                ):
                    raise ReconciliationRejected("container_ownership_rejected")
                if (
                    state["Running"] is not False
                    or state.get("Paused", False)
                    or state.get("Restarting", False)
                    or state["Status"] not in {"exited", "dead", "created"}
                ):
                    raise ReconciliationRejected("container_not_stopped")
                expires = datetime.fromisoformat(labels["testatlas.expires"])
                if expires.tzinfo is None or expires > now:
                    raise ReconciliationRejected("container_not_expired")
                observed.append(
                    dict(
                        id=container_id,
                        name=item["Name"],
                        kind=kind,
                        status=state["Status"],
                        expires=expires.isoformat(),
                    )
                )
        except (UnicodeError, KeyError, TypeError, json.JSONDecodeError) as exc:
            raise ReconciliationRejected("container_metadata_rejected") from exc
        # No timestamps from 'now' enter the digest; otherwise a reviewed preview cannot apply.
        proof = dict(attempt_id=str(attempt_id), target=target, containers=observed)
        digest = sha256(json.dumps(proof, sort_keys=True).encode()).hexdigest()
        return target, dict(
            attempt_id=str(attempt_id),
            status="eligible",
            kind=target["kind"],
            proof_digest=digest,
            containers=observed,
            daemon_sha256=sha256(daemon_id.encode()).hexdigest(),
        )

    async def apply(self, attempt_id, expected_digest, *, workers_stopped=False):
        if not workers_stopped or not re.fullmatch(r"[0-9a-f]{64}", expected_digest or ""):
            raise ReconciliationRejected("review_and_stopped_workers_required")
        target, preview = await self.inspect(attempt_id)
        if preview["proof_digest"] != expected_digest:
            raise ReconciliationRejected("recovery_preview_changed")
        for item in preview["containers"]:
            # Immutable ID, no --force: running or replaced resources are never killed by recovery.
            await self.checked("container", "rm", item["id"])
        if await self.inventory(attempt_id):
            raise ReconciliationRejected("container_absence_unconfirmed")
        daemon_id = (await self.checked("info", "--format", "{{.ID}}")).decode("ascii").strip()
        if daemon_id != target["daemon_id"]:
            raise ReconciliationRejected("recovery_daemon_mismatch")
        return self.store.finalize(
            attempt_id, target, expected_digest, [item["id"] for item in preview["containers"]]
        )


async def run(args):
    reconciler = Reconciler(build_workspace_store(Settings(), owner_id=args.owner_id))
    try:
        if args.apply:
            result = await reconciler.apply(
                args.attempt_id, args.expected_digest, workers_stopped=args.workers_stopped
            )
        else:
            _, result = await reconciler.inspect(args.attempt_id)
        print(json.dumps(result, sort_keys=True, indent=2))
        return 0
    except ReconciliationRejected as exc:
        print(json.dumps({"status": "blocked", "reason": str(exc)}))
        return 1
    except (ProcessLimit, OSError, ValueError, psycopg.Error):
        # No daemon output, traces, credential values or repository data in CLI errors.
        print(json.dumps({"status": "blocked", "reason": "reconciliation_not_verified"}))
        return 1


def main():
    parser = argparse.ArgumentParser(description="Preview/apply offline attempt reconciliation")
    parser.add_argument("--owner-id", type=UUID, required=True)
    parser.add_argument("--attempt-id", type=UUID, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument(
        "--workers-stopped", action="store_true", help="Assert all workers are stopped"
    )
    parser.add_argument("--expected-digest")
    raise SystemExit(asyncio.run(run(parser.parse_args())))


if __name__ == "__main__":
    main()
