"""Real PostgreSQL tests; privileged connections also exercise explicit owner filters."""

import os
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.domain.setup import RepositorySetupPlan
from testatlas.services.postgres_runs import PostgresRunStore
from testatlas.services.smoke_suite import build_run_plan

pytestmark = pytest.mark.skipif(
    os.environ.get("TESTATLAS_POSTGRES_TESTS") != "1", reason="Disposable PostgreSQL required"
)


@pytest.fixture
def owners():
    import psycopg

    a, b = uuid4(), uuid4()
    with psycopg.connect() as db:
        db.execute("INSERT INTO auth.users VALUES (%s),(%s)", (a, b))
    yield psycopg, a, b
    with psycopg.connect() as db:
        db.execute("DELETE FROM public.testatlas_runs WHERE owner_id IN (%s,%s)", (a, b))
        db.execute("DELETE FROM auth.users WHERE id IN (%s,%s)", (a, b))


def plan(identity):
    result = build_run_plan(
        UUID(int=identity),
        discover_repository_modules(
            GitHubRepositoryRef("example", "fixture"), "a" * 40, ("index.html",)
        ),
        RepositorySetupPlan(status="ready", commit_sha="a" * 40),
    )
    return result.model_copy(update={"created_at": datetime(2026, 1, 1, tzinfo=UTC)})


def test_owner_scoped_persistence_and_stable_cursor_pages(owners):
    driver, a, b = owners
    own, other = PostgresRunStore(driver.connect, a), PostgresRunStore(driver.connect, b)
    plans = [plan(i) for i in (1, 2, 3)]
    for item in plans:
        own.save(item)
    other.save(plan(4))
    assert own.get(plans[0].run_id) == plans[0]
    assert other.get(plans[0].run_id) is None
    assert own.get(UUID(int=4)) is None
    page, cursor = own.list_page(limit=2)
    assert page == [plans[2], plans[1]] and cursor == plans[1].run_id
    assert own.list_page(limit=2, before=cursor) == ([plans[0]], None)
    assert own.list_page(before=plans[0].run_id) == ([], None)
    assert own.list_recent() == list(reversed(plans))
    with pytest.raises(LookupError):
        own.list_page(before=UUID(int=4))
    with pytest.raises(driver.errors.UniqueViolation):
        other.save(plans[0])
    assert own.get(plans[0].run_id) == plans[0]
    for limit in (True, 0, 51, "2"):
        with pytest.raises(ValueError):
            own.list_page(limit=limit)
    for value in (None, str(a), "' OR true --"):
        with pytest.raises(ValueError):
            PostgresRunStore(driver.connect, value)
    with pytest.raises(ValueError):
        own.get(str(plans[0].run_id))


def test_inconsistent_persisted_metadata_is_rejected(owners):
    driver, a, _ = owners
    store = PostgresRunStore(driver.connect, a)
    item = plan(8)
    with pytest.raises(ValueError):
        store.save(item.model_copy(update={"created_at": datetime(2026, 1, 1)}))
    store.save(item)
    with driver.connect() as db:
        db.execute(
            "UPDATE public.testatlas_runs SET created_at = created_at + interval '1 second' "
            "WHERE id=%s",
            (item.run_id,),
        )
    with pytest.raises(ValueError):
        store.get(item.run_id)
    with pytest.raises(ValueError):
        store.list_page()
