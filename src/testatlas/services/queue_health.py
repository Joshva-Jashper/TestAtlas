"""Bounded queue-consumer contact registry; never grants, releases or steals a lease."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from testatlas.domain.queue_health import QueueHealth

CONTACT_SECONDS = 15
MAX_CONTACTS = 32

_MESSAGES = {
    "available": "A queue consumer reported recently and the worker slot is free. "
    "This does not verify runtime readiness or guarantee dispatch.",
    "no_consumer": "No queue consumer has reported recently. Start or inspect the dedicated "
    "queue worker; pending requests remain saved.",
    "occupied": "The worker slot is reserved and its queue consumer reported recently. "
    "This does not prove application progress or successful cleanup.",
    "owner_unobserved": "The worker slot is reserved but its owner's contact is unavailable "
    "or stale. The owner may be a direct execution or preflight. Inspect the worker and "
    "reconcile cleanup before releasing any lock; pending work will wait.",
    "cleanup_hold": "Unconfirmed cleanup or inconsistent active state blocks safe dispatch. "
    "An operator must reconcile the execution and containers. No lock has been released.",
}


class QueueHealthStore:
    def __init__(self, store, *, clock=None, initialize=True):
        self.store = store
        self.clock = clock or (lambda: datetime.now(UTC))
        if initialize:
            store.initialize_executions()

    def record(self, worker_id, attempt_id=None, stopped=False):
        worker_id = str(UUID(str(worker_id)))
        attempt_id = str(UUID(str(attempt_id))) if attempt_id is not None else None
        now = self.clock()
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            lease = db.execute("SELECT owner FROM worker_lease WHERE slot=1").fetchone()
            owner = lease[0] if lease else None
            # A completed/cancelled task may have released its slot since the last poll.
            if attempt_id != owner:
                attempt_id = None
            db.execute(
                "DELETE FROM queue_worker_contacts WHERE (attempt_id IS NULL OR attempt_id != ?) "
                "AND (stopped=1 OR last_seen < ?)",
                (owner or "", (now - timedelta(minutes=5)).isoformat()),
            )
            existing = db.execute(
                "SELECT 1 FROM queue_worker_contacts WHERE worker_id=?", (worker_id,)
            ).fetchone()
            if (
                existing is None
                and db.execute("SELECT count(*) FROM queue_worker_contacts").fetchone()[0]
                >= MAX_CONTACTS
            ):
                raise ValueError("Queue consumer contact capacity reached.")
            db.execute(
                "INSERT INTO queue_worker_contacts VALUES (?, ?, ?, ?) "
                "ON CONFLICT(worker_id) DO UPDATE SET last_seen=excluded.last_seen, "
                "attempt_id=excluded.attempt_id, stopped=excluded.stopped",
                (worker_id, now.isoformat(), attempt_id, int(stopped)),
            )

    def snapshot(self):
        now = self.clock()
        with self.store._connect() as db:
            db.execute("BEGIN")
            lease = db.execute("SELECT owner FROM worker_lease WHERE slot=1").fetchone()
            rows = db.execute(
                "SELECT last_seen,attempt_id,stopped FROM queue_worker_contacts"
            ).fetchall()
            counts = dict(
                db.execute(
                    "SELECT status,count(*) FROM execution_jobs "
                    "WHERE status IN ('queued','running') GROUP BY status"
                ).fetchall()
            )
            hold = (
                db.execute(
                    "SELECT 1 FROM preflights WHERE status != 'running' "
                    "AND json_extract(payload, '$.cleanup_confirmed')=0 "
                    "UNION ALL SELECT 1 FROM executions "
                    "WHERE json_extract(payload, '$.status') != 'running' "
                    "AND json_extract(payload, '$.cleanup_confirmed')=0 LIMIT 1"
                ).fetchone()
                is not None
            )
        contacts = [
            (datetime.fromisoformat(seen), attempt, bool(stopped))
            for seen, attempt, stopped in rows
        ]
        reporting = sum(
            not stopped and 0 <= (now - seen).total_seconds() <= CONTACT_SECONDS
            for seen, _, stopped in contacts
        )
        owner_contact = "not_applicable"
        last_seen = None
        if lease:
            matches = [entry for entry in contacts if entry[1] == lease[0]]
            owner_contact = "untracked"
            if matches:
                last_seen, _, stopped = max(matches, key=lambda entry: entry[0])
                age = (now - last_seen).total_seconds()
                owner_contact = (
                    "clock_uncertain"
                    if age < 0
                    else "stopped"
                    if stopped
                    else "recent"
                    if age <= CONTACT_SECONDS
                    else "stale"
                )
        state = (
            "cleanup_hold"
            if hold or (not lease and counts.get("running", 0))
            else "occupied"
            if lease and owner_contact == "recent"
            else "owner_unobserved"
            if lease
            else "available"
            if reporting
            else "no_consumer"
        )
        return QueueHealth(
            observed_at=now,
            queued_jobs=counts.get("queued", 0),
            running_jobs=counts.get("running", 0),
            consumers_reporting=reporting,
            worker_slot="reserved" if lease else "free",
            owner_contact=owner_contact,
            last_owner_heartbeat=last_seen,
            clock_warning=any(seen > now for seen, _, _ in contacts),
            dispatch_state=state,
            explanation=_MESSAGES[state],
        )
