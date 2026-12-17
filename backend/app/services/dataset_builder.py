"""Dataset Builder Service (Phase 26): consent-gated, anonymised JSONL extraction.

Privacy contract (enforced here, not only in the API layer):
- Extraction requires the user's explicit ``ai_training_opt_in`` consent
  (default off). Opting out / never opting in raises ``PermissionError``;
  there is no ``require_opt_in=False`` bypass in this service.
- Exported records are anonymised: no user/project/timeline/clip ids,
  emails, file paths or filenames. Free text is scrubbed for emails,
  UUIDs and filesystem paths, and identifier-like keys are dropped
  recursively from structured payloads.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.error_event import ErrorEvent
from app.models.memory import EditorDecisionPattern
from app.models.phase4 import Timeline
from app.models.project import Project
from app.models.user import User
from app.services.privacy import PrivacyManager, PrivacyViolationError

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_PATH_RE = re.compile(r"(?:[A-Za-z]:\\|/)[^\s\"']+")
_DROP_KEYS = {
    "user_id", "project_id", "timeline_id", "clip_id", "media_asset_id",
    "media_id", "email", "full_name", "name", "filename", "original_filename",
    "storage_key", "file_path", "path", "url",
}


def anonymise_text(value: Any) -> str:
    text = str(value or "")
    text = _EMAIL_RE.sub("[redacted-email]", text)
    text = _UUID_RE.sub("[redacted-id]", text)
    text = _PATH_RE.sub("[redacted-path]", text)
    return text


def anonymise_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(k): anonymise_value(v)
            for k, v in value.items()
            if str(k).lower() not in _DROP_KEYS
        }
    if isinstance(value, (list, tuple)):
        return [anonymise_value(v) for v in value]
    if isinstance(value, str):
        return anonymise_text(value)
    return value


class DatasetBuilder:
    """Extracts a consenting user's editing patterns into anonymised records."""

    def __init__(self, db_session: Any = None, output_dir: str = "data/datasets") -> None:
        self.db = db_session
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self._privacy = PrivacyManager()

    async def extract_user_training_records(
        self, db: AsyncSession, user: User
    ) -> List[Dict[str, Any]]:
        # Consent/opt-out is enforced in the service so no caller can bypass it.
        try:
            await self._privacy.assert_training_allowed(db, user)
        except PrivacyViolationError as exc:
            raise PermissionError(str(exc)) from exc

        records: List[Dict[str, Any]] = []

        patterns = (
            await db.execute(
                select(EditorDecisionPattern).where(
                    EditorDecisionPattern.user_id == user.id
                )
            )
        ).scalars().all()
        for p in patterns:
            records.append(
                {
                    "source": "editor_decision_pattern",
                    "prompt": anonymise_text(
                        f"Editing context={p.context_type}, decision={p.decision_type}"
                    ),
                    "completion": json.dumps(anonymise_value(p.pattern_data or {})),
                    "confidence": p.confidence_score,
                }
            )

        project_ids = list(
            (
                await db.execute(select(Project.id).where(Project.user_id == user.id))
            ).scalars().all()
        )
        if project_ids:
            errors = (
                await db.execute(
                    select(ErrorEvent).where(
                        ErrorEvent.project_id.in_(project_ids),
                        ErrorEvent.resolved.is_(True),
                    )
                )
            ).scalars().all()
            for ev in errors:
                records.append(
                    {
                        "source": "resolved_error_event",
                        "prompt": anonymise_text(
                            f"[{ev.event_type.value}] {ev.error_message}"
                        ),
                        "completion": anonymise_text(ev.suggested_fix or "resolved"),
                    }
                )

            timelines = (
                await db.execute(
                    select(Timeline).where(Timeline.project_id.in_(project_ids))
                )
            ).scalars().all()
            records.extend(self.extract_timeline_decisions(timelines))

        return records

    @staticmethod
    def extract_timeline_decisions(timelines: Iterable[Any]) -> List[Dict[str, Any]]:
        """Real extraction of director decisions stored on timelines.

        Reads ``timeline_json.metadata.director.decisions`` from each
        timeline (ORM object or plain dict). Decisions without a reason
        are skipped rather than padded with invented text; clip ids are
        replaced by a short one-way hash so records stay anonymised
        while still distinguishing clips within a dataset.
        """
        records: List[Dict[str, Any]] = []
        for tl in timelines or []:
            tl_json = tl.get("timeline_json") if isinstance(tl, dict) else getattr(tl, "timeline_json", None)
            meta = (tl_json or {}).get("metadata") or {}
            director = meta.get("director") or {}
            for dec in director.get("decisions") or []:
                if not isinstance(dec, dict):
                    continue
                reason = anonymise_text(dec.get("reason") or "").strip()
                if not reason:
                    continue
                clip_ref = dec.get("clip_id")
                clip_tag = (
                    hashlib.sha256(str(clip_ref).encode()).hexdigest()[:12]
                    if clip_ref
                    else "unknown"
                )
                records.append(
                    {
                        "source": "director_decision",
                        "prompt": f"Director decision for clip#{clip_tag}",
                        "completion": reason,
                    }
                )
        return records

    def export_to_jsonl(self, data: List[Dict[str, Any]], filename: str) -> str:
        safe_name = Path(filename or "dataset.jsonl").name
        if not safe_name.endswith(".jsonl"):
            safe_name = f"{safe_name}.jsonl"
        filepath = (self.output_dir / safe_name).resolve()
        filepath.relative_to(self.output_dir.resolve())
        with open(filepath, "w", encoding="utf-8") as f:
            for record in data:
                # Re-anonymise at the export boundary as defence in depth.
                f.write(json.dumps(anonymise_value(record), default=str) + "\n")
        return str(filepath)

    def list_exported_datasets(self) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        for path in sorted(self.output_dir.glob("*.jsonl")):
            with open(path, "r", encoding="utf-8") as f:
                lines = sum(1 for _ in f)
            items.append(
                {
                    "filename": path.name,
                    "records": lines,
                    "size_bytes": path.stat().st_size,
                }
            )
        return items
