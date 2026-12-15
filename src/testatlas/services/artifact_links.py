"""Durable issuance and revocation metadata; never store signed bearer capabilities."""

import hashlib


class ArtifactLinkStore:
    def __init__(self, store):
        self.store = store
        with store._connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS artifact_links ("
                "link_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, attempt_id TEXT NOT NULL, "
                "artifact_id TEXT NOT NULL, claims_sha256 TEXT NOT NULL, "
                "issued_at INTEGER NOT NULL, expires_at INTEGER NOT NULL, revoked_at INTEGER)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS artifact_links_scope "
                "ON artifact_links(run_id,attempt_id,artifact_id,issued_at,link_id)"
            )

    @staticmethod
    def claims_digest(claims):
        return hashlib.sha256(claims.model_dump_json().encode()).hexdigest()

    def register(self, claims):
        if claims.version != 2:
            raise ValueError("Only revocable grants may be registered.")
        with self.store._connect() as db:
            db.execute(
                "INSERT INTO artifact_links VALUES (?,?,?,?,?,?,?,NULL)",
                (
                    claims.nonce,
                    str(claims.run_id),
                    str(claims.attempt_id),
                    claims.artifact_id,
                    self.claims_digest(claims),
                    claims.issued_at,
                    claims.expires_at,
                ),
            )

    def active(self, claims):
        with self.store._connect() as db:
            row = db.execute(
                "SELECT claims_sha256,revoked_at FROM artifact_links WHERE link_id=? "
                "AND run_id=? AND attempt_id=? AND artifact_id=?",
                (claims.nonce, str(claims.run_id), str(claims.attempt_id), claims.artifact_id),
            ).fetchone()
        return row is not None and row[1] is None and row[0] == self.claims_digest(claims)

    def list(self, run_id, attempt_id, artifact_id, *, now, before=None):
        scope = (str(run_id), str(attempt_id), artifact_id)
        with self.store._connect() as db:
            cursor = None
            if before is not None:
                cursor = db.execute(
                    "SELECT issued_at,link_id FROM artifact_links WHERE run_id=? "
                    "AND attempt_id=? AND artifact_id=? AND link_id=?",
                    (*scope, before),
                ).fetchone()
                if cursor is None:
                    raise KeyError("Evidence link not found.")
            query = (
                "SELECT link_id,issued_at,expires_at,revoked_at FROM artifact_links "
                "WHERE run_id=? AND attempt_id=? AND artifact_id=?"
            )
            args = scope
            if cursor is not None:
                query += " AND (issued_at,link_id)<(?,?)"
                args += tuple(cursor)
            rows = db.execute(
                query + " ORDER BY issued_at DESC,link_id DESC LIMIT 51", args
            ).fetchall()
        return {
            "links": [
                dict(
                    link_id=row[0],
                    issued_at=row[1],
                    expires_at=row[2],
                    revoked_at=row[3],
                    status="revoked"
                    if row[3] is not None
                    else "expired"
                    if row[2] <= now
                    else "active",
                )
                for row in rows[:50]
            ],
            "next_before": rows[49][0] if len(rows) > 50 else None,
        }

    def revoke(self, run_id, attempt_id, artifact_id, link_id, now):
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            scope = (str(run_id), str(attempt_id), artifact_id, link_id)
            changed = db.execute(
                "UPDATE artifact_links SET revoked_at=COALESCE(revoked_at,?) WHERE "
                "run_id=? AND attempt_id=? AND artifact_id=? AND link_id=?",
                (now, *scope),
            ).rowcount
            if not changed:
                raise KeyError("Evidence link not found.")
            stamp = db.execute(
                "SELECT revoked_at FROM artifact_links WHERE link_id=?", (link_id,)
            ).fetchone()[0]
        return {"link_id": link_id, "revoked_at": stamp, "status": "revoked"}
