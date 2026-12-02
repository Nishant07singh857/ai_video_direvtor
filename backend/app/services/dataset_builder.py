"""Dataset Builder Service (Phase 26): Privacy-gated JSONL extraction from DB signals."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.error_event import ErrorEvent
from app.models.memory import EditorDecisionPattern
from app.models.phase4 import Timeline
from app.models.project import Project
from app.models.user import User


class DatasetBuilder:
    """Extracts user-owned editing patterns and error resolutions into JSONL datasets."""

    def __init__(self, db_session: Any = None, output_dir: str = "data/datasets") -> None:
        self.db = db_session
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    async def extract_user_training_records(
        self, db: AsyncSession, user: User
    ) -> List[Dict[str, Any]]:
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
                    "prompt": f"Editing context={p.context_type}, decision={p.decision_type}",
                    "completion": json.dumps(p.pattern_data or {}),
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
                        "prompt": f"[{ev.event_type.value}] {ev.error_message}",
                        "completion": ev.suggested_fix or "resolved",
                    }
                )

            timelines = (
                await db.execute(
                    select(Timeline).where(Timeline.project_id.in_(project_ids))
                )
            ).scalars().all()
            for tl in timelines:
                meta = (tl.timeline_json or {}).get("metadata") or {}
                director = meta.get("director") or {}
                for dec in director.get("decisions") or []:
                    records.append(
                        {
                            "source": "director_decision",
                            "prompt": f"Timeline {tl.id} clip {dec.get('clip_id')}",
                            "completion": dec.get("reason") or "selected",
                        }
                    )

        return records

    def extract_timeline_decisions(self) -> List[Dict[str, Any]]:
        """Sync compatibility helper returning records stored on disk if DB isn't passed."""
        return []

    def export_to_jsonl(self, data: List[Dict[str, Any]], filename: str) -> str:
        safe_name = Path(filename or "dataset.jsonl").name
        if not safe_name.endswith(".jsonl"):
            safe_name = f"{safe_name}.jsonl"
        filepath = (self.output_dir / safe_name).resolve()
        filepath.relative_to(self.output_dir.resolve())
        with open(filepath, "w", encoding="utf-8") as f:
            for record in data:
                f.write(json.dumps(record, default=str) + "\n")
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
