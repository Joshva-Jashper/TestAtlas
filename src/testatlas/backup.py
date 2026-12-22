"""Offline backup/restore CLI. Explicit paths; never load .env or enable execution."""

import argparse
import json
from pathlib import Path

from testatlas.services.database_backup import BackupError, copy_database, verify_backup


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print(json.dumps({"status": "blocked", "reason_code": "invalid_arguments"}))
        raise SystemExit(2)


def main(argv=None):
    parser = _Parser(description="Create, verify or restore a private TestAtlas database snapshot.")
    parser.add_argument("operation", choices=("create", "verify", "restore"))
    parser.add_argument("--database", type=Path, required=True, help="Source database or snapshot")
    parser.add_argument("--output", type=Path, help="New private file; existing files are refused")
    parser.add_argument("--workers-stopped", action="store_true")
    parser.add_argument(
        "--expected-sha256", help="Reviewed snapshot checksum, required for restore"
    )
    parser.add_argument("--timeout-seconds", type=int, default=60)
    args = parser.parse_args(argv)
    try:
        if args.operation == "verify":
            if args.output is not None or args.expected_sha256 is not None or args.workers_stopped:
                raise BackupError("invalid_arguments")
            report = verify_backup(args.database, timeout_seconds=args.timeout_seconds)
        else:
            if args.output is None or (
                args.operation == "create" and args.expected_sha256 is not None
            ):
                raise BackupError("invalid_arguments")
            report = copy_database(
                args.database,
                args.output,
                workers_stopped=args.workers_stopped,
                restore=args.operation == "restore",
                expected_sha256=args.expected_sha256,
                timeout_seconds=args.timeout_seconds,
            )
    except KeyboardInterrupt:
        print(json.dumps({"status": "blocked", "reason_code": "interrupted"}))
        return 130
    except BackupError as error:
        print(json.dumps({"status": "blocked", "reason_code": str(error)}))
        return 2
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
