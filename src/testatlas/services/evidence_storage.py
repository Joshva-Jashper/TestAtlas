"""Shared limits for stored artifact payloads, independent of runner output budgets."""

DEFAULT_EVIDENCE_LIMIT_BYTES = 1024**3
MIN_EVIDENCE_LIMIT_BYTES = 1024**2
MAX_EVIDENCE_LIMIT_BYTES = 1024**4


class EvidenceStorageFull(ValueError):
    pass


class StoragePolicyChanged(ValueError):
    pass


class EvidenceStorage:
    def __init__(self, store):
        self.store = store

    @staticmethod
    def read(db):
        row = db.execute(
            "SELECT limit_bytes,revision FROM evidence_storage_policy WHERE slot=1"
        ).fetchone()
        if row is None:
            raise ValueError("Evidence storage policy is unavailable.")
        used, count = db.execute(
            "SELECT COALESCE(SUM(length(content)),0),COUNT(*) FROM evidence"
        ).fetchone()
        return {
            "limit_bytes": row[0],
            "revision": row[1],
            "used_bytes": used,
            "available_bytes": max(0, row[0] - used),
            "artifact_count": count,
            "over_limit": used > row[0],
        }

    def snapshot(self):
        with self.store._connect() as db:
            # Keep policy and usage in one read snapshot while writers/purges race.
            db.execute("BEGIN")
            return self.read(db)

    def update(self, limit_bytes, expected_revision):
        if (
            type(limit_bytes) is not int
            or not MIN_EVIDENCE_LIMIT_BYTES <= limit_bytes <= MAX_EVIDENCE_LIMIT_BYTES
            or type(expected_revision) is not int
            or not 0 <= expected_revision <= 2**63 - 2
        ):
            raise ValueError("Evidence storage policy exceeds the supported profile.")
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            result = db.execute(
                "UPDATE evidence_storage_policy SET limit_bytes=?,revision=revision+1 "
                "WHERE slot=1 AND revision=?",
                (limit_bytes, expected_revision),
            )
            if not result.rowcount:
                raise StoragePolicyChanged("Evidence storage policy changed; refresh and retry.")
            return self.read(db)
