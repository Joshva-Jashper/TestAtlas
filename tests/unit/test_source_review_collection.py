"""Collection is commit pinned, bounded and independent of operator/tenant storage."""

import asyncio

import pytest
from test_source_analysis import SHA, contract, plan

from testatlas.services.source_review import collect_source_analysis


@pytest.mark.asyncio
async def test_collection_filters_files_and_bounds_parallel_reads():
    paths = ("openapi.json", *(f"page{i}.html" for i in range(7)), ".env", "secrets.json")
    parent = plan(paths)
    active, peak, reads = 0, 0, []

    class Client:
        async def list_commit_files(self, repository, commit):
            assert str(repository) and commit == SHA
            return paths

        async def read_source_file(self, repository, commit, path):
            nonlocal active, peak
            assert commit == SHA
            active += 1
            peak = max(peak, active)
            reads.append(path)
            await asyncio.sleep(0)
            active -= 1
            return contract() if path == "openapi.json" else "<h1>Fixture</h1>"

    result = await collect_source_analysis(parent, Client(), 1)
    assert result.run_id == parent.run_id and result.commit_sha == SHA
    assert len(reads) == 8 and peak == 4
    assert ".env" not in reads and "secrets.json" not in reads
    assert len(result.selected_files) == 8


@pytest.mark.asyncio
async def test_collection_enforces_a_total_deadline():
    class Client:
        async def list_commit_files(self, *_):
            await asyncio.Event().wait()

    with pytest.raises(TimeoutError):
        await collect_source_analysis(plan(), Client(), 0.01)
