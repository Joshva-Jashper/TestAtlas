"""The shared scoped, unpurged, integrity-checked artifact download boundary."""

import asyncio
import re
from hashlib import sha256

from fastapi import HTTPException
from fastapi.responses import Response

from testatlas.services.artifact_grants import metadata_digest


async def load_artifact(store, run_id, attempt_id, artifact_id, *, expected_metadata=None):
    attempt = await asyncio.to_thread(store.get_execution, run_id, attempt_id)
    artifact = (
        next((a for a in attempt.artifacts if a.artifact_id == artifact_id), None)
        if attempt
        else None
    )
    if artifact is None:
        raise HTTPException(404, "Artifact not found.")
    if expected_metadata is not None and metadata_digest(artifact) != expected_metadata:
        raise HTTPException(401, "Evidence link is invalid or expired.")
    if await asyncio.to_thread(store.artifact_purge, attempt_id):
        raise HTTPException(410, "Evidence file expired under retention.")
    content = await asyncio.to_thread(store.read_artifact, attempt_id, artifact_id)
    if content is None:
        if await asyncio.to_thread(store.artifact_purge, attempt_id):
            raise HTTPException(410, "Evidence file expired under retention.")
        raise HTTPException(404, "Artifact not found.")
    if len(content) != artifact.size_bytes or sha256(content).hexdigest() != artifact.sha256:
        raise HTTPException(502, "Stored artifact failed integrity validation.")
    return artifact, content


def artifact_response(artifact, content):
    filename = re.sub(r"[^A-Za-z0-9_.-]", "-", artifact.relative_path)[:180] or "evidence.bin"
    return Response(
        content,
        media_type=artifact.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )
