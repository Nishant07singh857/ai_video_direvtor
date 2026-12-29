"""Serve signed utility-panel outputs (see services/utility_download)."""
from __future__ import annotations

import mimetypes
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from app.services.utility_download import verify

router = APIRouter()


@router.get("/download")
async def download_utility_output(
    path: str = Query(...),
    expires: int = Query(...),
    sig: str = Query(...),
):
    # No session required: the HMAC signature + expiry issued to the
    # authenticated creator is the capability (same pattern as the
    # review-portal video), which also lets <img> previews load.
    if not verify(path, expires, sig):
        raise HTTPException(status_code=403, detail="Invalid or expired download link")
    candidate = Path(path).resolve()
    if not candidate.is_file():
        raise HTTPException(status_code=404, detail="Output file no longer exists")
    media_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
    return FileResponse(candidate, filename=candidate.name, media_type=media_type)
