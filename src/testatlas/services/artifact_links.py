"""Durable issuance and revocation metadata; never store signed bearer capabilities."""

import hashlib


class ArtifactLinkStore:
    def __init__(self, store):
        self.store = store

    @staticmethod
    def claims_digest(claims):
        return hashlib.sha256(claims.model_dump_json().encode()).hexdigest()

    def register(self, claims):
        if claims.version != 2:
            raise ValueError("Only revocable grants may be registered.")
        with self.store._connect() as db:
            db.execute(
                "INSERT INTO artifact_links VALUES (%s,%s,%s,%s,%s,%s,%s,NULL)",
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
                "SELECT claims_sha256,revoked_at FROM artifact_links WHERE link_id=%s "
                "AND run_id=%s AND attempt_id=%s AND artifact_id=%s",
                (claims.nonce, str(claims.run_id), str(claims.attempt_id), claims.artifact_id),
            ).fetchone()
        return row is not None and row[1] is None and row[0] == self.claims_digest(claims)

    def list(self, run_id, attempt_id, artifact_id, *, now, before=None):
        scope = (str(run_id), str(attempt_id), artifact_id)
        with self.store._connect() as db:
            cursor = None
            if before is not None:
                cursor = db.execute(
                    "SELECT issued_at,link_id FROM artifact_links WHERE run_id=%s "
                    "AND attempt_id=%s AND artifact_id=%s AND link_id=%s",
                    (*scope, before),
                ).fetchone()
                if cursor is None:
                    raise KeyError("Evidence link not found.")
            query = (
                "SELECT link_id,issued_at,expires_at,revoked_at FROM artifact_links "
                "WHERE run_id=%s AND attempt_id=%s AND artifact_id=%s"
            )
            args = scope
            if cursor is not None:
                query += " AND (issued_at,link_id)<(%s,%s)"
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
            scope = (str(run_id), str(attempt_id), artifact_id, link_id)
            changed = db.execute(
                "UPDATE artifact_links SET revoked_at=COALESCE(revoked_at,%s) WHERE "
                "run_id=%s AND attempt_id=%s AND artifact_id=%s AND link_id=%s",
                (now, *scope),
            ).rowcount
            if not changed:
                raise KeyError("Evidence link not found.")
            stamp = db.execute(
                "SELECT revoked_at FROM artifact_links WHERE link_id=%s", (link_id,)
            ).fetchone()[0]
        return {"link_id": link_id, "revoked_at": stamp, "status": "revoked"}
