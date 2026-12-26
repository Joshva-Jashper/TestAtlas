"""Staged PostgreSQL saved-plan store; callers supply a trusted owner and connection factory.

Not wired into HTTP routes or workers. The factory must return a fresh psycopg-style
connection context manager (transaction commit/rollback and close on exit).
"""

from uuid import UUID

from testatlas.domain.run_plan import SavedRunPlan


class PostgresRunStore:
    def __init__(self, connection_factory, owner_id: UUID):
        self._uuid(owner_id)
        self._connect = connection_factory
        self.owner_id = owner_id

    @staticmethod
    def _uuid(value):
        if not isinstance(value, UUID):
            raise ValueError("A trusted UUID identity is required.")

    def _decode(self, row):
        plan = SavedRunPlan.model_validate(row[3])
        if plan.run_id != row[0] or self.owner_id != row[1] or plan.created_at != row[2]:
            raise ValueError("Saved PostgreSQL plan identity mismatch.")
        return plan

    def save(self, plan: SavedRunPlan):
        if plan.created_at.utcoffset() is None:
            raise ValueError("Saved PostgreSQL plans require an aware creation time.")
        with self._connect() as db, db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO public.testatlas_runs (id,owner_id,created_at,payload) "
                "VALUES (%s,%s,%s,%s::jsonb)",
                (plan.run_id, self.owner_id, plan.created_at, plan.model_dump_json()),
            )

    def get(self, run_id: UUID):
        self._uuid(run_id)
        with self._connect() as db, db.cursor() as cursor:
            cursor.execute(
                "SELECT id,owner_id,created_at,payload FROM public.testatlas_runs "
                "WHERE owner_id=%s AND id=%s",
                (self.owner_id, run_id),
            )
            row = cursor.fetchone()
        return self._decode(row) if row else None

    def list_recent(self):
        return self.list_page()[0]

    def list_page(self, *, limit=50, before=None):
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("Run page limit must be 1..50.")
        if before is not None:
            self._uuid(before)
        with self._connect() as db, db.cursor() as cursor:
            # Cursor lookup and page read share one stable read-only snapshot.
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            where, values = "", (self.owner_id,)
            if before is not None:
                cursor.execute(
                    "SELECT id,owner_id,created_at,payload FROM public.testatlas_runs "
                    "WHERE owner_id=%s AND id=%s",
                    (self.owner_id, before),
                )
                row = cursor.fetchone()
                if row is None:
                    raise LookupError("Run cursor not found.")
                self._decode(row)
                where = "AND (created_at,id) < (%s,%s) "
                values += (row[2], row[0])
            cursor.execute(
                "SELECT id,owner_id,created_at,payload FROM public.testatlas_runs "
                "WHERE owner_id=%s " + where + "ORDER BY created_at DESC,id DESC LIMIT %s",
                (*values, limit + 1),
            )
            plans = [self._decode(row) for row in cursor.fetchall()]
        return plans[:limit], plans[limit - 1].run_id if len(plans) > limit else None
