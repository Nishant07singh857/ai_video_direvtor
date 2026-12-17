"""Correction log (formerly mislabelled "RLHF") -- Phase 25.

This is NOT reinforcement learning from human feedback: there is no reward
model, preference optimisation, or automatic retraining. It is an append-only
JSONL correction/error log whose recent entries can be summarised into an
LLM prompt ("avoid these past mistakes") and reviewed offline. The module
and route names keep the legacy ``rlhf`` spelling only for backward
compatibility; new code should use ``CorrectionLogEngine`` /
``get_correction_log_engine``.

  - capture_user_correction()  — stores prompt/AI-out/correction triple
  - log_render_failure()       — structured error event with suggested fix
  - get_recent_corrections()   — last N entries for the correction API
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


class CorrectionLogEngine:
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
            logger.warning("Correction log write failed: %s", exc)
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
        """Store a prompt/AI-output/user-correction triple in the correction log."""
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

    async def suggest_fix(self, error_type: str, error_msg: str) -> str:
        """
        Analyze recent error logs of error_type, synthesize correction context,
        and query the LLM (or diagnostic heuristics) to produce an actionable fix.
        """
        all_entries = self._read_all()
        # Find similar recent errors
        matching = [
            e for e in all_entries
            if e.get("error_type") == error_type
            or e.get("event_type") == error_type
            or error_type in str(e.get("context", {}))
        ][-5:]

        correction_context = self.generate_correction_prompt()
        history_lines = []
        for m in matching:
            m_msg = m.get("error_message") or m.get("error_detail") or ""
            m_fix = m.get("suggested_fix")
            if m_fix:
                history_lines.append(f"- Past issue: {m_msg[:120]} -> Fix: {m_fix}")

        prompt = (
            f"You are an AI video editor diagnostic engine.\n"
            f"An error occurred:\n"
            f"Error Type: {error_type}\n"
            f"Error Details: {error_msg}\n\n"
        )
        if correction_context:
            prompt += f"{correction_context}\n\n"
        if history_lines:
            prompt += "Past similar issues and fixes:\n" + "\n".join(history_lines) + "\n\n"

        prompt += 'Provide a single concise, practical technical recommendation to fix this error. Respond in JSON format: {"suggestion": "<your recommendation here>"}'

        # Attempt to call LLM via BaseVideoAgent from swarm_orchestrator
        try:
            from app.services.swarm_orchestrator import BaseVideoAgent
            agent = BaseVideoAgent()
            resp = await agent.call_llm(prompt)
            if isinstance(resp, dict) and resp.get("suggestion"):
                return str(resp["suggestion"])
        except Exception as exc:
            logger.warning("LLM suggestion call failed: %s, using diagnostic heuristics", exc)

        # Robust diagnostic heuristic fallback based on error details
        lower_msg = (error_msg or "").lower()
        if "filter_complex" in lower_msg or "syntax" in lower_msg:
            return "Inspect filter_complex graph: verify semicolons between filter chains and check that input stream labels match clip counts."
        elif "no such file" in lower_msg or "does not exist" in lower_msg:
            return "Verify that all referenced media asset files exist on disk or storage volume before rendering."
        elif "codec" in lower_msg or "encoder" in lower_msg:
            return "Switch export video codec to standard libx264 with pixel format yuv420p for maximum compatibility."
        elif "audio" in lower_msg or "channel" in lower_msg:
            return "Ensure all audio inputs are resampled to 48000Hz stereo (aresample=48000) before concatenation."
        elif "timeout" in lower_msg or "killed" in lower_msg:
            return "Timeline render exceeded timeout. Reduce resolution or render preview chunks."
        else:
            return f"Review configuration for {error_type}. Ensure inputs are valid and restart render with safe preset defaults."

    def summarize_pending_corrections(self) -> Dict[str, int]:
        """Count pending corrections in the JSONL log without claiming automatic model retraining."""
        count = len([e for e in self._read_all() if e.get("status") == "pending_review"])
        logger.info("Correction log: %d pending corrections available for offline review", count)
        return {"pending_corrections": count}


# Backward-compatible aliases (legacy "RLHF"/"learning" naming).
ContinuousLearningEngine = CorrectionLogEngine

# Module-level singleton
_engine: Optional[CorrectionLogEngine] = None


def get_correction_log_engine() -> CorrectionLogEngine:
    global _engine
    if _engine is None:
        _engine = CorrectionLogEngine()
    return _engine


def get_learning_engine() -> CorrectionLogEngine:
    """Legacy alias for get_correction_log_engine()."""
    return get_correction_log_engine()


async def suggest_fix(error_type: str, error_msg: str) -> str:
    """Convenience module function for generating a fix suggestion."""
    engine = get_correction_log_engine()
    return await engine.suggest_fix(error_type=error_type, error_msg=error_msg)
