"""Shared version snapshot storage helper backed by Project.description.

Preserves any non-version plain-text project description alongside version snapshots
by storing ``VERSIONS_JSON:{"text": ..., "versions": [...]}`` while staying
backward-compatible with legacy ``VERSIONS_JSON:[...]`` payloads.
"""

from __future__ import annotations

import json
from typing import Any, List, Tuple


_PREFIX = "VERSIONS_JSON:"


def unpack_project_versions(description: str | None) -> Tuple[str | None, List[dict[str, Any]]]:
    """Return ``(plain_description, versions_list)`` from a Project.description string."""
    raw = description or ""
    if not raw.startswith(_PREFIX):
        return (description, [])

    payload_str = raw[len(_PREFIX):]
    try:
        parsed = json.loads(payload_str)
    except Exception:
        return (None, [])

    if isinstance(parsed, list):
        return (None, parsed)
    if isinstance(parsed, dict):
        versions = parsed.get("versions")
        return (parsed.get("text"), versions if isinstance(versions, list) else [])
    return (None, [])


def pack_project_versions(plain_description: str | None, versions: List[dict[str, Any]]) -> str:
    """Serialize versions and optional plain description into the canonical marker format."""
    if plain_description:
        return _PREFIX + json.dumps({"text": plain_description, "versions": versions})
    return _PREFIX + json.dumps(versions)
