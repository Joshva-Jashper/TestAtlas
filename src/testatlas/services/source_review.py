"""Bounded commit-pinned source collection shared by operator and personal workspaces."""

import asyncio

from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.services.github_metadata import read_in_parallel
from testatlas.services.source_analysis import analyze_sources, select_source_files


async def collect_source_analysis(plan, client, timeout_seconds):
    repository = GitHubRepositoryRef(*plan.inventory.repository.split("/"))
    async with asyncio.timeout(timeout_seconds):
        paths = await client.list_commit_files(repository, plan.inventory.commit_sha)
        selected, omitted = select_source_files(plan, paths)
        semaphore = asyncio.Semaphore(4)

        async def read(path):
            async with semaphore:
                return await client.read_source_file(repository, plan.inventory.commit_sha, path)

        contents = await read_in_parallel(*(read(path) for path in selected))
    return analyze_sources(plan, selected, omitted, dict(zip(selected, contents, strict=True)))
