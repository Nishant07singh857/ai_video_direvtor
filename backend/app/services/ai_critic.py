from __future__ import annotations

import copy
import json
import logging
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

from app.core.timeline import normalize_timeline
from app.services.swarm_orchestrator import BaseVideoAgent

try:
    from app.services.ai_memory import get_ai_context, record_edit_pattern
except ImportError:
    from backend.app.services.ai_memory import get_ai_context, record_edit_pattern

logger = logging.getLogger(__name__)


class CriticIssue(BaseModel):
    issue: str
    timestamp: float = 0.0
    clip_id: Optional[str] = None
    severity: str = "Medium"  # "Low", "Medium", "High"
    category: str = "pacing"  # "pacing", "story_coherence", "audio_sync", "continuity"
    explanation: str
    suggested_fix: str
    confidence: float = 0.85


class CriticReport(BaseModel):
    score: float = 0.0  # Overall quality score (0 - 100)
    pacing_score: float = 0.0  # Pacing score (0 - 100)
    story_coherence_score: float = 0.0  # Story coherence (0 - 100)
    audio_sync_score: float = 0.0  # Audio sync quality (0 - 100)
    continuity_score: float = 0.0  # Backwards compatibility (0 - 100)
    overall_pacing_score: float = 0.0  # Backwards compatibility (0.0 - 1.0)
    evaluation_mode: str = "deterministic_heuristics"
    issues: List[CriticIssue] = Field(default_factory=list)
    suggestions: List[str] = Field(default_factory=list)


class AICriticService(BaseVideoAgent):
    """Phase 7: AI Critic Backend.
    
    Evaluates rendered timeline JSON for:
    - Pacing (shot durations, rhythm, slow/fast cuts)
    - Story coherence (logical progression, narrative arc, continuity)
    - Audio sync quality (audio alignment, voiceover/bgm presence)
    Returns structured 0-100 scores and actionable suggestions.
    Provides self_revise() to automatically patch timeline issues.
    """

    def __init__(self):
        super().__init__()

    async def analyze(
        self,
        timeline: Dict[str, Any],
        user_id: str = "default",
        db: Optional[Any] = None,
    ) -> CriticReport:
        norm_timeline = normalize_timeline(timeline)

        # 1. Fetch AI memory context
        try:
            memory_context = await get_ai_context(user_id=user_id, db=db)
        except Exception as exc:
            logger.warning("Failed to get AI memory context: %s", exc)
            memory_context = ""
        
        # 2. Run deterministic heuristic evaluations
        heuristic_issues = []
        heuristic_issues.extend(self._evaluate_pacing(norm_timeline))
        heuristic_issues.extend(self._evaluate_repetition(norm_timeline))
        heuristic_issues.extend(self._evaluate_continuity(norm_timeline))
        heuristic_issues.extend(self._evaluate_audio_sync(norm_timeline))

        # 3. Build LLM prompt with timeline metrics and memory context
        prompt = self._build_llm_prompt(norm_timeline, heuristic_issues, memory_context=memory_context)

        # 4. Call LLM using swarm_orchestrator call_llm pattern
        llm_data: Dict[str, Any] = {}
        try:
            llm_data = await self.call_llm(prompt)
        except Exception as exc:
            logger.warning("AI Critic LLM call failed or not configured, using heuristic scoring: %s", exc)

        # 5. Synthesize report from LLM + heuristics
        report = self._build_report(norm_timeline, heuristic_issues, llm_data)
        return report

    async def self_revise(
        self,
        timeline: Dict[str, Any],
        report: Optional[CriticReport] = None,
        user_id: str = "default",
        db: Optional[Any] = None,
        confirmed: bool = True,
    ) -> Dict[str, Any]:
        """Automatically patch timeline JSON to resolve issues found in critique."""
        norm_timeline = normalize_timeline(timeline)
        before_timeline = copy.deepcopy(norm_timeline)

        if report is None:
            report = await self.analyze(norm_timeline, user_id=user_id, db=db)

        revised = copy.deepcopy(norm_timeline)

        # Attempt LLM-assisted revision if configured
        try:
            memory_context = await get_ai_context(user_id=user_id, db=db)
            revision_prompt = self._build_revision_prompt(revised, report, memory_context=memory_context)
            llm_revision = await self.call_llm(revision_prompt)
            if isinstance(llm_revision, dict) and "tracks" in llm_revision:
                revised = normalize_timeline(llm_revision)
                if confirmed:
                    try:
                        await record_edit_pattern(
                            user_id=user_id,
                            edit_type="critic_revision",
                            before_json=before_timeline,
                            after_json=revised,
                            db=db,
                        )
                    except Exception as exc:
                        logger.warning("Failed to record critic revision edit pattern: %s", exc)
                return revised
        except Exception as exc:
            logger.info("AI Critic LLM revision skipped/failed, applying deterministic patches: %s", exc)

        # Deterministic patch pipeline
        revised = self._patch_remove_flash_frames(revised)
        revised = self._patch_close_gaps_and_overlaps(revised)
        revised = self._patch_align_audio(revised)
        revised = normalize_timeline(revised)

        # After critique, if user confirms the revision, call record_edit_pattern
        if confirmed:
            try:
                await record_edit_pattern(
                    user_id=user_id,
                    edit_type="critic_revision",
                    before_json=before_timeline,
                    after_json=revised,
                    db=db,
                )
            except Exception as exc:
                logger.warning("Failed to record critic revision edit pattern: %s", exc)

        return revised

    # --- Heuristic Analyzers ---

    def _evaluate_pacing(self, timeline: Dict[str, Any]) -> List[CriticIssue]:
        issues = []
        tracks = timeline.get("tracks", [])
        for track in tracks:
            if track.get("type") == "video":
                clips = track.get("clips", [])
                for clip in clips:
                    duration = clip.get("timeline_duration", clip.get("duration", 0.0))
                    clip_id = clip.get("id")
                    start = clip.get("timeline_start", 0.0)

                    if 0 < duration < 0.5:
                        issues.append(
                            CriticIssue(
                                issue="Clip too short / Flash frame",
                                timestamp=start,
                                clip_id=clip_id,
                                severity="High",
                                category="pacing",
                                explanation=f"Clip {clip_id} duration of {duration:.2f}s is under 0.5s and causes visual stutter.",
                                suggested_fix="Extend clip duration to at least 1.0s or remove it from the timeline.",
                                confidence=0.95,
                            )
                        )
                    elif duration > 12.0:
                        issues.append(
                            CriticIssue(
                                issue="Clip too long / Dragging pacing",
                                timestamp=start,
                                clip_id=clip_id,
                                severity="Medium",
                                category="pacing",
                                explanation=f"Clip {clip_id} duration of {duration:.2f}s may drag pacing without cutaways or B-roll.",
                                suggested_fix="Trim clip or split it with intermediate B-roll inserts.",
                                confidence=0.80,
                            )
                        )
        return issues

    def _evaluate_repetition(self, timeline: Dict[str, Any]) -> List[CriticIssue]:
        issues = []
        tracks = timeline.get("tracks", [])
        for track in tracks:
            if track.get("type") == "video":
                clips = sorted(track.get("clips", []), key=lambda x: x.get("timeline_start", 0.0))
                for i in range(1, len(clips)):
                    prev_clip = clips[i - 1]
                    curr_clip = clips[i]
                    prev_src = prev_clip.get("source", {}).get("storage_key") or prev_clip.get("asset_id")
                    curr_src = curr_clip.get("source", {}).get("storage_key") or curr_clip.get("asset_id")
                    if prev_src and curr_src and prev_src == curr_src:
                        # Adjacent same source check
                        issues.append(
                            CriticIssue(
                                issue="Repetitive shot source / Jarring jump cut",
                                timestamp=curr_clip.get("timeline_start", 0.0),
                                clip_id=curr_clip.get("id"),
                                severity="Medium",
                                category="story_coherence",
                                explanation="Adjacent clips originate from the exact same media source asset.",
                                suggested_fix="Insert a B-roll cutaway or change scale/angle between consecutive cuts.",
                                confidence=0.85,
                            )
                        )
        return issues

    def _evaluate_continuity(self, timeline: Dict[str, Any]) -> List[CriticIssue]:
        issues = []
        tracks = timeline.get("tracks", [])
        for track in tracks:
            if track.get("type") == "video":
                clips = sorted(track.get("clips", []), key=lambda x: x.get("timeline_start", 0.0))
                for i in range(1, len(clips)):
                    prev_clip = clips[i - 1]
                    curr_clip = clips[i]
                    prev_end = prev_clip.get("timeline_end", prev_clip.get("timeline_start", 0) + prev_clip.get("timeline_duration", 0))
                    curr_start = curr_clip.get("timeline_start", 0.0)
                    gap = curr_start - prev_end

                    if gap > 0.08:
                        issues.append(
                            CriticIssue(
                                issue="Black gap detected between shots",
                                timestamp=prev_end,
                                clip_id=curr_clip.get("id"),
                                severity="High",
                                category="continuity",
                                explanation=f"Unintended gap of {gap:.2f}s creates a black flash frame.",
                                suggested_fix="Ripple delete gap to snap adjacent clips together.",
                                confidence=0.95,
                            )
                        )
                    elif gap < -0.05:
                        issues.append(
                            CriticIssue(
                                issue="Clips collision / overlap on single track",
                                timestamp=curr_start,
                                clip_id=curr_clip.get("id"),
                                severity="High",
                                category="continuity",
                                explanation=f"Clips overlap by {abs(gap):.2f}s on the same track.",
                                suggested_fix="Trim previous clip tail or shift subsequent clip forward.",
                                confidence=0.95,
                            )
                        )
        return issues

    def _evaluate_audio_sync(self, timeline: Dict[str, Any]) -> List[CriticIssue]:
        issues = []
        tracks = timeline.get("tracks", [])
        has_video = any(t.get("type") == "video" and t.get("clips") for t in tracks)
        audio_tracks = [t for t in tracks if t.get("type") == "audio"]

        if has_video and not audio_tracks:
            issues.append(
                CriticIssue(
                    issue="Missing audio track",
                    timestamp=0.0,
                    severity="Medium",
                    category="audio_sync",
                    explanation="Timeline contains video tracks but lacks dedicated audio/soundtrack tracks.",
                    suggested_fix="Add background music or voiceover audio track to match video pacing.",
                    confidence=0.85,
                )
            )
        elif audio_tracks:
            for track in audio_tracks:
                clips = sorted(track.get("clips", []), key=lambda x: x.get("timeline_start", 0.0))
                for clip in clips:
                    start = clip.get("timeline_start", 0.0)
                    duration = clip.get("timeline_duration", 0.0)
                    if duration < 0.2:
                        issues.append(
                            CriticIssue(
                                issue="Audio fragment too short",
                                timestamp=start,
                                clip_id=clip.get("id"),
                                severity="Low",
                                category="audio_sync",
                                explanation=f"Audio clip {clip.get('id')} duration is under 0.2s, likely an audio click or pop.",
                                suggested_fix="Remove micro audio fragment or fade in/out smoothly.",
                                confidence=0.80,
                            )
                        )
        return issues

    # --- Prompt Construction ---

    def _build_llm_prompt(
        self,
        timeline: Dict[str, Any],
        heuristic_issues: List[CriticIssue],
        memory_context: str = "",
    ) -> str:
        simplified_tracks = []
        for track in timeline.get("tracks", []):
            clips_summary = [
                {
                    "id": c.get("id"),
                    "start": c.get("timeline_start"),
                    "end": c.get("timeline_end"),
                    "duration": c.get("timeline_duration"),
                }
                for c in track.get("clips", [])
            ]
            simplified_tracks.append({
                "id": track.get("id"),
                "type": track.get("type"),
                "clips": clips_summary,
            })

        system_prompt = f"""You are an expert AI video editor critic.
Known user preferences:
{memory_context or 'No known user preferences.'}

Analyze this timeline edit and provide feedback:
Evaluate this timeline JSON for:
1. Pacing (shot lengths, rhythm, whether cuts feel too rapid or slow)
2. Story coherence (narrative structure, jump cut jarringness, continuity)
3. Audio sync quality (dialogue and music alignment)

Timeline Summary: {json.dumps(simplified_tracks)}
Total Duration: {timeline.get('total_duration', 0.0)}s
Pre-detected issues: {[i.model_dump() for i in heuristic_issues]}

Return a valid JSON object matching this exact schema:
{{
  "score": float (0-100 overall score),
  "pacing_score": float (0-100),
  "story_coherence_score": float (0-100),
  "audio_sync_score": float (0-100),
  "suggestions": ["list of specific actionable improvements"],
  "issues": [
    {{
      "issue": "string",
      "timestamp": float,
      "clip_id": "string or null",
      "severity": "Low"|"Medium"|"High",
      "category": "pacing"|"story_coherence"|"audio_sync"|"continuity",
      "explanation": "string",
      "suggested_fix": "string",
      "confidence": float
    }}
  ]
}}"""
        return system_prompt

    def _build_revision_prompt(
        self,
        timeline: Dict[str, Any],
        report: CriticReport,
        memory_context: str = "",
    ) -> str:
        pref_block = f"Known user preferences:\n{memory_context}\n\n" if memory_context else ""
        return (
            f"You are an expert Video Editor repairing a timeline.\n"
            f"{pref_block}"
            f"Current Timeline: {json.dumps(timeline)}\n"
            f"Critique Report Issues: {json.dumps([i.model_dump() for i in report.issues])}\n"
            "Fix the issues by updating clip start/duration/end times, removing micro flash frames, "
            "and closing gaps. Return ONLY the repaired timeline JSON object."
        )

    # --- Synthesis & Patching ---

    def _build_report(
        self,
        timeline: Dict[str, Any],
        heuristic_issues: List[CriticIssue],
        llm_data: Dict[str, Any],
    ) -> CriticReport:
        # Deduplicate and combine issues
        all_issues: List[CriticIssue] = list(heuristic_issues)
        if "issues" in llm_data and isinstance(llm_data["issues"], list):
            for raw_issue in llm_data["issues"]:
                if isinstance(raw_issue, dict):
                    try:
                        issue_obj = CriticIssue(**raw_issue)
                        # Check duplicate
                        if not any(
                            abs(i.timestamp - issue_obj.timestamp) < 0.2 and i.issue == issue_obj.issue
                            for i in all_issues
                        ):
                            all_issues.append(issue_obj)
                    except Exception:
                        pass

        all_clips = [c for t in timeline.get("tracks", []) for c in t.get("clips", [])]
        if not all_clips:
            empty_issue = CriticIssue(
                issue="Empty timeline",
                timestamp=0.0,
                clip_id=None,
                severity="High",
                category="story_coherence",
                explanation="Timeline contains no video or audio clips to critique.",
                suggested_fix="Add at least one clip to the timeline before running critique.",
                confidence=1.0,
            )
            return CriticReport(
                score=0.0,
                pacing_score=0.0,
                story_coherence_score=0.0,
                audio_sync_score=0.0,
                continuity_score=0.0,
                overall_pacing_score=0.0,
                evaluation_mode="deterministic_heuristics",
                issues=[empty_issue],
                suggestions=[empty_issue.suggested_fix],
            )

        # Calculate score deductions from measured issues
        high_cnt = sum(1 for i in all_issues if i.severity == "High")
        med_cnt = sum(1 for i in all_issues if i.severity == "Medium")
        low_cnt = sum(1 for i in all_issues if i.severity == "Low")

        calculated_score = max(10.0, min(100.0, 100.0 - (high_cnt * 12.0 + med_cnt * 6.0 + low_cnt * 2.0)))

        pacing_issues = sum(1 for i in all_issues if i.category == "pacing")
        story_issues = sum(1 for i in all_issues if i.category in ("story_coherence", "continuity"))
        audio_issues = sum(1 for i in all_issues if i.category == "audio_sync")

        def calc_subscore(issue_count: int) -> float:
            return max(15.0, min(100.0, 100.0 - (issue_count * 10.0)))

        score = float(llm_data["score"]) if llm_data.get("score") is not None else calculated_score
        pacing_score = float(llm_data["pacing_score"]) if llm_data.get("pacing_score") is not None else calc_subscore(pacing_issues)
        story_score = float(llm_data["story_coherence_score"]) if llm_data.get("story_coherence_score") is not None else calc_subscore(story_issues)
        audio_score = float(llm_data["audio_sync_score"]) if llm_data.get("audio_sync_score") is not None else calc_subscore(audio_issues)

        suggestions = list(llm_data.get("suggestions") or [])
        if not suggestions:
            for issue in all_issues:
                suggestions.append(f"At {issue.timestamp:.2f}s: {issue.suggested_fix}")
        if not suggestions:
            suggestions.append("No pacing, repetition, or audio-sync structural defects detected.")

        return CriticReport(
            score=round(score, 1),
            pacing_score=round(pacing_score, 1),
            story_coherence_score=round(story_score, 1),
            audio_sync_score=round(audio_score, 1),
            continuity_score=round(story_score, 1),
            overall_pacing_score=round(pacing_score / 100.0, 2),
            evaluation_mode="llm_and_heuristics" if llm_data else "deterministic_heuristics",
            issues=all_issues,
            suggestions=suggestions,
        )

    def _patch_remove_flash_frames(self, timeline: Dict[str, Any]) -> Dict[str, Any]:
        """Remove micro-clips under 0.4s that act as flash frames."""
        for track in timeline.get("tracks", []):
            if track.get("type") == "video":
                valid_clips = []
                for clip in track.get("clips", []):
                    dur = clip.get("timeline_duration", clip.get("duration", 0.0))
                    if dur >= 0.4:
                        valid_clips.append(clip)
                track["clips"] = valid_clips
        return timeline

    def _patch_close_gaps_and_overlaps(self, timeline: Dict[str, Any]) -> Dict[str, Any]:
        """Ripple align sequential video clips so gaps and collisions are eliminated."""
        for track in timeline.get("tracks", []):
            if track.get("type") == "video":
                clips = sorted(track.get("clips", []), key=lambda x: x.get("timeline_start", 0.0))
                cursor = 0.0
                for clip in clips:
                    dur = clip.get("timeline_duration", clip.get("duration", 1.0))
                    clip["timeline_start"] = cursor
                    clip["timeline_duration"] = dur
                    clip["timeline_end"] = cursor + dur
                    cursor += dur
                track["clips"] = clips
        return timeline

    def _patch_align_audio(self, timeline: Dict[str, Any]) -> Dict[str, Any]:
        """Snap audio clips to start within timeline total duration bounds."""
        total_duration = max(
            [
                c.get("timeline_end", 0.0)
                for t in timeline.get("tracks", [])
                if t.get("type") == "video"
                for c in t.get("clips", [])
            ]
            + [0.0]
        )
        for track in timeline.get("tracks", []):
            if track.get("type") == "audio":
                for clip in track.get("clips", []):
                    if clip.get("timeline_start", 0.0) > total_duration:
                        clip["timeline_start"] = max(0.0, total_duration - 1.0)
                        clip["timeline_end"] = clip["timeline_start"] + clip.get("timeline_duration", 1.0)
        return timeline


_critic_service: Optional[AICriticService] = None


def get_ai_critic_service() -> AICriticService:
    global _critic_service
    if _critic_service is None:
        _critic_service = AICriticService()
    return _critic_service
