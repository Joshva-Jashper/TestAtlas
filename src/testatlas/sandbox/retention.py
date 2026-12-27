"""Preview or explicitly purge old exact-attempt evidence; never starts a worker."""

import argparse
import json
from uuid import UUID

import psycopg

from testatlas.config import Settings
from testatlas.services.evidence_retention import EvidenceRetention, RetentionRejected
from testatlas.services.tenant_runtime import build_workspace_store


def run(args):
    try:
        store = build_workspace_store(Settings(), owner_id=args.owner_id)
        store.initialize_executions()
        service = EvidenceRetention(store)
        if args.apply:
            result = service.apply(
                args.attempt_id, args.expected_digest, minimum_age_days=args.minimum_age_days
            )
        else:
            result = service.preview(args.attempt_id, minimum_age_days=args.minimum_age_days)
        print(json.dumps(result, sort_keys=True, indent=2))
        return 0
    except RetentionRejected as exc:
        print(json.dumps({"status": "blocked", "reason": str(exc)}))
    except (OSError, ValueError, TypeError, psycopg.Error):
        print(json.dumps({"status": "blocked", "reason": "retention_not_verified"}))
    return 1


def main():
    parser = argparse.ArgumentParser(description="Preview/apply exact-attempt evidence retention")
    parser.add_argument("--owner-id", type=UUID, required=True)
    parser.add_argument("--attempt-id", type=UUID, required=True)
    parser.add_argument("--minimum-age-days", type=int, default=30)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--expected-digest")
    raise SystemExit(run(parser.parse_args()))


if __name__ == "__main__":
    main()
