"""Ordering guarantees for PostgreSQL writes when a worker is cancelled."""

import asyncio


async def durable_write(function, *args):
    # Cancelling to_thread does not stop its thread. Wait for that write before a terminal
    # state is written, so an older phase cannot overwrite cancellation or timeout later.
    pending = asyncio.create_task(asyncio.to_thread(function, *args))
    try:
        return await asyncio.shield(pending)
    except asyncio.CancelledError:
        await pending
        raise
