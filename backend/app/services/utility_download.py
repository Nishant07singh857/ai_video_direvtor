"""Signed, expiring download URLs for utility-panel outputs.

Utility endpoints (speed ramp, thumbnail, title cards, voice dubbing,
batch export) write files under MEDIA_STORAGE_ROOT subdirs or the
thumbnail temp dir.  Returning the raw server path left the UI with a
dead end; instead each response now carries ``download_url`` — an
HMAC-signed, expiring path served by ``GET /utility/download`` which
only serves files inside the known utility output roots.
"""
from __future__ import annotations

import hashlib
import hmac
import tempfile
import time
from pathlib import Path
from urllib.parse import quote

from app.core.config import settings

_TTL = 3600


def utility_roots() -> list[Path]:
    media = Path(settings.MEDIA_STORAGE_ROOT)
    return [
        (media / name).resolve()
        for name in ("speed_ramp", "titles", "dubbed", "batch_exports")
    ] + [Path(tempfile.gettempdir(), "ai_video_director_thumbnails").resolve()]


def is_utility_output(path: str) -> bool:
    try:
        candidate = Path(path).resolve()
    except (OSError, ValueError):
        return False
    return any(candidate == root or root in candidate.parents
               for root in utility_roots())


def _sign(path: str, expires: int) -> str:
    msg = f"utility:{path}:{expires}".encode()
    return hmac.new(settings.SECRET_KEY.encode(), msg, hashlib.sha256).hexdigest()


def signed_download_url(path: str | None) -> str | None:
    if not path or not is_utility_output(path):
        return None
    resolved = str(Path(path).resolve())
    expires = int(time.time()) + _TTL
    return (f"{settings.API_V1_PREFIX}/utility/download?path={quote(resolved, safe='')}"
            f"&expires={expires}&sig={_sign(resolved, expires)}")


def with_download_url(payload: dict, key: str = "output_path") -> dict:
    url = signed_download_url(payload.get(key))
    if url:
        payload["download_url"] = url
    return payload


def verify(path: str, expires: int, sig: str) -> bool:
    if int(time.time()) > expires or not is_utility_output(path):
        return False
    return hmac.compare_digest(_sign(str(Path(path).resolve()), expires), sig)
