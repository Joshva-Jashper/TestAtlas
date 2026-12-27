from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID

import pytest
from pg_fixtures import dump_store, store_for
from test_preflight_service import make_plan

from testatlas.services.workspace_status import ObservationStore


def test_keyset_pages_keep_ties_stable_across_insertions_and_restart(tmp_path):
    store = store_for(tmp_path / "workspace")
    plan = make_plan().model_copy(update={"created_at": datetime(2026, 1, 1, tzinfo=UTC)})
    for number in range(1, 108):
        store.save(plan.model_copy(update={"run_id": UUID(int=number)}))
    first, cursor = store.list_page()
    assert [item.run_id.int for item in first] == list(range(107, 57, -1))
    assert cursor == UUID(int=58) and store.list_recent() == first
    store.save(plan.model_copy(update={"run_id": UUID(int=200)}))
    restarted = store_for(store.owner_id)
    before = sha256(dump_store(store)).hexdigest()
    second, cursor = ObservationStore(store).list_page(before=cursor)
    assert [item.run_id.int for item in second] == list(range(57, 7, -1))
    third, end = restarted.list_page(before=cursor)
    assert [item.run_id.int for item in third] == list(range(7, 0, -1)) and end is None
    assert len({item.run_id for item in first + second + third}) == 107
    assert sha256(dump_store(store)).hexdigest() == before
    with store._connect() as db:
        assert "run_plan_order" in {
            row[0]
            for row in db.execute("SELECT indexname FROM pg_indexes WHERE tablename='run_plans'")
        }


def test_empty_bounds_and_unknown_cursor_do_not_create_a_partial_page(tmp_path):
    store = store_for(tmp_path / "empty-workspace")
    assert store.list_page() == ([], None)
    for limit in (0, 51, True, "20"):
        with pytest.raises(ValueError):
            store.list_page(limit=limit)
    with pytest.raises(LookupError):
        store.list_page(before=UUID(int=1))
