"""Owner-scoped Supabase PostgreSQL backup/restore CLI."""

import argparse
import json
from pathlib import Path
from uuid import UUID

from testatlas.config import Settings
from testatlas.services.database_backup import BackupError, copy_database, verify_backup
from testatlas.services.tenant_runtime import build_workspace_store


def main(argv=None):
    parser = argparse.ArgumentParser(description="Back up or restore one Supabase workspace.")
    parser.add_argument("operation", choices=("create", "verify", "restore"))
    parser.add_argument("--file", type=Path, required=True)
    parser.add_argument("--owner-id", type=UUID)
    parser.add_argument("--workers-stopped", action="store_true")
    parser.add_argument("--expected-sha256")
    parser.add_argument("--timeout-seconds", type=int, default=60)
    args = parser.parse_args(argv)
    try:
        if args.operation == "verify":
            report = verify_backup(args.file, timeout_seconds=args.timeout_seconds)
        else:
            store = build_workspace_store(Settings(), owner_id=args.owner_id)
            report = copy_database(
                args.file if args.operation == "restore" else store,
                store if args.operation == "restore" else args.file,
                workers_stopped=args.workers_stopped,
                restore=args.operation == "restore",
                expected_sha256=args.expected_sha256,
                timeout_seconds=args.timeout_seconds,
            )
    except (BackupError, ValueError, RuntimeError):
        print(json.dumps({"status": "blocked", "reason_code": "backup_not_verified"}))
        return 2
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
