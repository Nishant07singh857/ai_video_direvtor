"""RLHF / Error-Learning loop — Phase 25.

Captures user corrections, render failures, and manual edits into a
portable JSONL log (path resolved relative to the project root, not
hardcoded to D:\\). Provides:
  - capture_user_correction()  — stores prompt/AI-out/correction triple
  - log_render_failure()       — structured error event with suggested fix
  - get_recent_corrections()   — last N entries for the /rlhf/corrections API
  - generate_correction_prompt() — summary string injected into LLM prompts
"""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Resolve path relative to the repo root (2 parents up from this file)
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
_DEFAULT_LOG = _REPO_ROOT / "logs" / "correction_logs.jsonl"


class ContinuousLearningEngine:
    def __init__(self, log_file_path: Optional[str] = None):
        self.log_file_path = Path(log_file_path) if log_file_path else _DEFAULT_LOG
        self.log_file_path.parent.mkdir(parents=True, exist_ok=True)

    # ── Internal ──────────────────────────────────────────────────────────────

    def _append(self, entry: Dict[str, Any]) -> bool:
        """Append one JSON line. Never raises — returns False on failure."""
        try:
            with open(self.log_file_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, default=str) + "\n")
            return True
        except Exception as exc:
            logger.warning("RLHF log write failed: %s", exc)
            return False

    def _read_all(self) -> List[Dict[str, Any]]:
        if not self.log_file_path.exists():
            return []
        entries: List[Dict[str, Any]] = []
        with open(self.log_file_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        entries.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass
        return entries

    # ── Public API ─────────────────────────────────────────────────────────────

    def capture_user_correction(
        self,
        original_prompt: str,
        ai_output: str,
        user_correction: str,
        new_correct_output: str,
        project_id: Optional[str] = None,
    ) -> bool:
        """Store a prompt/AI-output/user-correction triple for RLHF."""
        return self._append({
            "event_type": "user_correction",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "project_id": project_id,
            "original_prompt": original_prompt,
            "ai_output": ai_output,
            "user_correction": user_correction,
            "new_correct_output": new_correct_output,
            "status": "pending_review",
        })

    async def log_render_failure(
        self,
        error_type: str = "ffmpeg_error",
        error_message: str = "",
        context: Optional[Dict[str, Any]] = None,
        suggested_fix: Optional[str] = None,
        timeline_id: Optional[str] = None,
        error_msg: Optional[str] = None,
        ffmpeg_cmd: Optional[str] = None,
        project_id: Optional[str] = None,
    ) -> bool:
        """Log a render/FFmpeg failure with optional suggested fix."""
        msg = error_msg or error_message or "FFmpeg render failure"
        ctx = dict(context or {})
        if timeline_id:
            ctx["timeline_id"] = str(timeline_id)
        if ffmpeg_cmd:
            ctx["ffmpeg_cmd"] = str(ffmpeg_cmd)
        if project_id:
            ctx["project_id"] = str(project_id)

        return self._append({
            "event_type": "render_failure",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "error_type": error_type,
            "error_message": msg,
            "context": ctx,
            "suggested_fix": suggested_fix,
        })

    def log_api_error(
        self,
        endpoint: str,
        status_code: int,
        error_detail: str,
        retry_strategy: Optional[str] = None,
    ) -> bool:
        """Log an API-level error for pattern detection."""
        return self._append({
            "event_type": "api_error",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "endpoint": endpoint,
            "status_code": status_code,
            "error_detail": error_detail,
            "retry_strategy": retry_strategy,
        })

    def get_recent_corrections(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Return the last `limit` correction entries (newest first)."""
        return list(reversed(self._read_all()))[:limit]

    def generate_correction_prompt(self, limit: int = 5) -> str:
        """
        Summarise recent user corrections into a short string that can be
        prepended to an LLM system prompt so the AI avoids past mistakes.
        """
        all_entries = self._read_all()
        corrections = [e for e in all_entries if e.get("event_type") == "user_correction"]
        if not corrections:
            return ""
        recent = corrections[-limit:]
        lines = []
        for c in recent:
            if c.get("user_correction"):
                lines.append(f"- Previously incorrect: {c['user_correction']}")
        if not lines:
            return ""
        return "Avoid these past mistakes:\n" + "\n".join(lines)

    def trigger_background_retraining(self) -> None:
        """
        Placeholder: in a production system this would enqueue a fine-tune job.
        For now, log a structured entry so operators can see it.
        """
        count = len([e for e in self._read_all() if e.get("status") == "pending_review"])
        logger.info("RLHF: %d pending corrections available for retraining", count)


# Module-level singleton
_engine: Optional[ContinuousLearningEngine] = None


def get_learning_engine() -> ContinuousLearningEngine:
    global _engine
    if _engine is None:
        _engine = ContinuousLearningEngine()
    return _engine
