import inspect
import json
import logging
import uuid
from collections import Counter
from typing import Optional, List, Dict, Any
from dataclasses import dataclass
from enum import Enum as PyEnum

from sqlalchemy import select, text as sql_text
from app.models import (
    AnalysisJob,
    AudioAnalysis,
    MediaAsset,
    Project,
    StoryCandidate,
    StoryStatus,
    Timeline,
    TranscriptSegment,
    VideoScene,
    VideoShot,
)

from app.core import database
from app.core.config import settings
from app.services.knowledge_graph import get_knowledge_graph_service

logger = logging.getLogger(__name__)

# Storyline modes.  These labels are persisted in narrative_arc["mode"] and
# surfaced on the timeline so a viewer/operator can tell exactly what
# produced a story: real perception evidence, plain source analysis, or a
# validated LLM draft.  Nothing is ever labelled "llm" unless the LLM
# output passed grounding validation below.
MODE_DETERMINISTIC_PERCEPTION = "deterministic_grounded_perception"
MODE_DETERMINISTIC_SOURCE = "deterministic_source_grounded"
MODE_LLM_GROUNDED = "llm_grounded"


class StoryStructureType(str, PyEnum):
    CHRONOLOGICAL = "chronological"
    HIGHLIGHT_REEL = "highlight_reel"
    EMOTIONAL_NARRATIVE = "emotional_narrative"
    DOCUMENTARY = "documentary"
    EDUCATIONAL = "educational"
    PERCEPTION_GROUNDED = "perception_grounded"


@dataclass
class StoryCandidateDraft:
    """Draft story candidate before persistence."""
    title: str
    description: str
    narrative_arc: Dict[str, Any]
    structure_type: StoryStructureType
    themes: List[str]
    tone: str
    estimated_duration: float
    confidence: float
    source_media_asset_ids: List[uuid.UUID]
    source_shot_ids: List[uuid.UUID]
    source_analysis_job_ids: List[uuid.UUID]


# ---------------------------------------------------------------------------
# Perception evidence (Team A contract, consumed defensively)
#
# Contract: ``perception_events`` table (kind in object_detection /
# ocr_text / transcript / dialogue, label, text, confidence, start_time,
# end_time, shot_id, media_asset_id, source, model_name) and
# ``app.services.perception_service.build_perception_summary(db, project_id)``
# returning a dict whose ``timeline`` list carries those events merged with
# pre-existing transcript segments (model_name="transcript_segments").
# Every import/query here is defensive: if the perception layer is absent,
# the table is missing, or it is simply empty, storyline generation falls
# back to the previous source-grounded behaviour instead of failing.
# ---------------------------------------------------------------------------

def _event_value(raw: Any, *keys: str) -> Any:
    """First present value among ``keys`` on a dict or ORM/object row."""
    for key in keys:
        if isinstance(raw, dict):
            if raw.get(key) is not None:
                return raw.get(key)
        elif getattr(raw, key, None) is not None:
            return getattr(raw, key)
    return None


def _as_float(value: Any) -> Optional[float]:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def normalize_perception_event(raw: Any, origin: str = "perception") -> Optional[Dict[str, Any]]:
    """Normalize one perception/summary row to a plain grounded-event dict."""
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = {"label": raw}
    # Nested payload/metadata dicts (defensive; top-level keys win).
    if isinstance(raw, dict):
        merged: Dict[str, Any] = {}
        for nest_key in ("payload", "metadata", "details", "data"):
            nested = raw.get(nest_key)
            if isinstance(nested, dict):
                merged.update(nested)
        merged.update(raw)
        raw = merged
    label = _event_value(raw, "label", "entity", "name", "class_name", "object", "value")
    text_value = _event_value(raw, "text", "ocr_text", "transcript", "caption", "recognized_text")
    kind = str(_event_value(raw, "kind", "event_type", "type", "category", "source_kind") or "").lower()
    if not kind:
        kind = "object_detection" if label else "transcript"
    start = _as_float(_event_value(raw, "start_time", "start", "timestamp", "time", "first_seen"))
    end = _as_float(_event_value(raw, "end_time", "end", "last_seen"))
    if start is not None and end is None:
        end = start
    if start is None and end is not None:
        start = end
    label = str(label).strip() if label else ""
    text_value = str(text_value).strip() if text_value else ""
    if not label and not text_value:
        return None
    shot_id = _event_value(raw, "shot_id", "video_shot_id")
    media_id = _event_value(raw, "media_asset_id", "media_id", "asset_id")
    model_name = _event_value(raw, "model_name")
    # Summary-merged transcript segments are real evidence but they are not
    # perception-table rows; keep that distinction for mode labelling.
    if model_name == "transcript_segments":
        origin = "transcript_segment"
    return {
        "id": str(_event_value(raw, "id", "event_id") or ""),
        "kind": kind,
        "label": label,
        "text": text_value,
        "confidence": _as_float(_event_value(raw, "confidence", "score", "probability")),
        "start_time": start,
        "end_time": end,
        "shot_id": str(shot_id) if shot_id else None,
        "media_asset_id": str(media_id) if media_id else None,
        "source": str(_event_value(raw, "source") or ""),
        "model_name": str(model_name) if model_name else None,
        "origin": origin,
    }


def _extract_summary_events(summary: Any) -> List[Dict[str, Any]]:
    """Pull grounded events out of a build_perception_summary() result."""
    events: List[Dict[str, Any]] = []
    if isinstance(summary, (list, tuple)):
        for item in summary:
            event = normalize_perception_event(item)
            if event:
                events.append(event)
        return events
    if not isinstance(summary, dict):
        return events
    # Preferred: the merged, timestamped timeline.
    for key in ("timeline", "events", "items"):
        rows = summary.get(key)
        if isinstance(rows, list) and rows:
            for item in rows:
                event = normalize_perception_event(item)
                if event:
                    events.append(event)
            if events:
                return events
    # Aggregate fallbacks (objects counter / ocr_texts / dialogue lists).
    objects = summary.get("objects") or summary.get("entities") or {}
    if isinstance(objects, dict):
        for label in objects:
            event = normalize_perception_event({"kind": "object_detection", "label": label})
            if event:
                events.append(event)
    elif isinstance(objects, list):
        for item in objects:
            event = normalize_perception_event(
                item if isinstance(item, dict) else {"kind": "object_detection", "label": item}
            )
            if event:
                events.append(event)
    for key, kind in (("ocr_texts", "ocr_text"), ("dialogue", "transcript"),
                      ("transcripts", "transcript"), ("detections", "object_detection")):
        rows = summary.get(key)
        if isinstance(rows, list):
            for item in rows:
                if isinstance(item, dict):
                    item = {"kind": kind, **item}
                elif kind == "object_detection":
                    item = {"kind": kind, "label": item}
                else:
                    item = {"kind": kind, "text": item}
                event = normalize_perception_event(item)
                if event:
                    events.append(event)
    return events


def _dedupe_events(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: Dict[tuple, Dict[str, Any]] = {}
    for event in events:
        key = (
            event.get("kind"), (event.get("label") or "").lower(),
            (event.get("text") or "").lower(),
            None if event.get("start_time") is None else round(event["start_time"], 3),
            event.get("shot_id"),
        )
        existing = seen.get(key)
        # Prefer the perception-table row over a summary-merged duplicate.
        if existing is None or (
            existing.get("origin") != "perception" and event.get("origin") == "perception"
        ):
            seen[key] = event
    return sorted(
        seen.values(),
        key=lambda e: (e["start_time"] is None, e["start_time"] or 0.0, e.get("kind") or ""),
    )


async def load_perception_events(
    db: Any,
    project_id: uuid.UUID,
    media_asset_ids: Optional[List[Any]] = None,
) -> List[Dict[str, Any]]:
    """Load grounded perception events for a project; [] when unavailable.

    Tries, in order, each inside a savepoint so a missing table/module can
    never poison the caller's transaction:
    1. perception_service.build_perception_summary(db, project_id)
    2. the PerceptionEvent ORM model, filtered by project
    3. raw SQL over the perception_events table
    Results are merged and de-duplicated.  Empty/missing perception is a
    normal state, not an error.
    """
    collected: List[Dict[str, Any]] = []

    # 1. Summary service (the documented Team A contract).
    try:
        from app.services.perception_service import build_perception_summary

        async with db.begin_nested():
            summary = build_perception_summary(db, project_id)
            if inspect.isawaitable(summary):
                summary = await summary
        collected.extend(_extract_summary_events(summary))
    except Exception as exc:  # module/table absent or summary failed
        logger.info("perception summary unavailable for storyline: %s", exc)

    # 2. ORM model, if present.
    model = None
    for module_name in ("app.models.perception", "app.models"):
        try:
            module = __import__(module_name, fromlist=["PerceptionEvent"])
            model = getattr(module, "PerceptionEvent", None)
            if model is not None:
                break
        except Exception:
            continue
    if model is not None:
        try:
            async with db.begin_nested():
                stmt = select(model)
                if hasattr(model, "project_id"):
                    stmt = stmt.where(model.project_id == project_id)
                elif media_asset_ids and hasattr(model, "media_asset_id"):
                    stmt = stmt.where(model.media_asset_id.in_(list(media_asset_ids)))
                else:
                    stmt = None  # cannot attribute rows to this project
                rows = (await db.execute(stmt)).scalars().all() if stmt is not None else []
            for row in rows:
                event = normalize_perception_event(row)
                if event:
                    collected.append(event)
        except Exception as exc:
            logger.info("perception model query unavailable for storyline: %s", exc)
    else:
        # 3. Raw table fallback (no ORM model importable).
        try:
            async with db.begin_nested():
                result = await db.execute(
                    sql_text(
                        "SELECT * FROM perception_events "
                        "WHERE REPLACE(CAST(project_id AS TEXT), '-', '') = :pid"
                    ),
                    {"pid": str(project_id).replace("-", "").lower()},
                )
                rows = [dict(r) for r in result.mappings().all()]
            for row in rows:
                event = normalize_perception_event(row)
                if event:
                    collected.append(event)
        except Exception as exc:
            logger.info("perception_events table unavailable for storyline: %s", exc)

    return _dedupe_events(collected)


def has_perception_events(events: List[Dict[str, Any]]) -> bool:
    """True when at least one event came from the perception layer itself
    (not merely a pre-existing transcript segment merged into a summary)."""
    return any(e.get("origin") == "perception" for e in events)


def perception_entities(events: List[Dict[str, Any]], limit: int = 8) -> List[str]:
    """Real detected entity labels, ranked by count x confidence."""
    scores: Counter = Counter()
    display: Dict[str, str] = {}
    for event in events:
        label = (event.get("label") or "").strip()
        if not label or event.get("kind") in ("transcript", "dialogue"):
            continue
        key = label.lower()
        display.setdefault(key, label)
        scores[key] += 0.5 + (event.get("confidence") or 0.5)
    return [display[k] for k, _ in scores.most_common(limit)]


def perception_texts(events: List[Dict[str, Any]], limit: int = 6) -> List[str]:
    """Real OCR / transcript text snippets, in timeline order."""
    texts: List[str] = []
    for event in events:
        text_value = (event.get("text") or "").strip()
        if text_value and text_value not in texts:
            texts.append(text_value)
        if len(texts) >= limit:
            break
    return texts


def _event_public(event: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "kind": event.get("kind"),
        "label": event.get("label") or None,
        "text": event.get("text") or None,
        "confidence": event.get("confidence"),
        "start_time": event.get("start_time"),
        "end_time": event.get("end_time"),
        "shot_id": event.get("shot_id"),
        "media_asset_id": event.get("media_asset_id"),
        "source": event.get("source") or None,
    }


def _shots_for_events(
    events: List[Dict[str, Any]], shots: List[Any]
) -> List[Any]:
    """Shots referenced by, or overlapping, the given events (time order)."""
    by_id = {str(s.id): s for s in shots}
    chosen: Dict[str, Any] = {}
    for event in events:
        shot_id = event.get("shot_id")
        if shot_id and shot_id in by_id:
            chosen[shot_id] = by_id[shot_id]
            continue
        start = event.get("start_time")
        if start is None:
            continue
        for shot in shots:
            if event.get("media_asset_id") and str(shot.media_asset_id) != event["media_asset_id"]:
                continue
            if shot.start_time <= start < shot.end_time or (
                start == shot.end_time == shot.start_time
            ):
                chosen[str(shot.id)] = shot
                break
    return sorted(chosen.values(), key=lambda s: (s.start_time, str(s.id)))


async def _call_llm(prompt: str) -> Dict[str, Any]:
    """Boundary to the existing LLM transport (swarm_orchestrator.call_llm).

    Imported lazily so tests can mock either this function or
    ``app.services.swarm_orchestrator.call_llm``; no other transport is
    invented here.
    """
    from app.services.swarm_orchestrator import call_llm

    return await call_llm(prompt)


def llm_configured() -> bool:
    """LLM story writing runs only when explicitly enabled AND configured
    (the transport itself requires URL + model)."""
    return bool(settings.LLM_ENABLED and settings.LLM_API_URL and settings.LLM_MODEL)


def validate_llm_story(
    payload: Any,
    events: List[Dict[str, Any]],
    shots: List[Any],
) -> tuple[Optional[Dict[str, Any]], List[str]]:
    """Validate an LLM story draft against grounded evidence.

    Every referenced shot_id must be a real project shot, every timestamp
    must match a real event/shot boundary (within 0.05s rounding), and
    every named entity/theme must literally appear in a detected label or
    OCR/transcript text.  Any violation rejects the whole draft so the
    caller falls back to the deterministic grounded candidate.
    """
    errors: List[str] = []
    if not isinstance(payload, dict):
        return None, ["llm_output_not_a_json_object"]
    title = payload.get("title")
    if not isinstance(title, str) or not title.strip():
        errors.append("missing_title")
    acts = payload.get("acts")
    if not isinstance(acts, list) or not acts:
        return None, errors + ["missing_acts"]
    if len(acts) > 10:
        errors.append("too_many_acts")

    shot_ids = {str(s.id) for s in shots}
    allowed_timestamps: List[float] = []
    for event in events:
        for key in ("start_time", "end_time"):
            if event.get(key) is not None:
                allowed_timestamps.append(float(event[key]))
    for shot in shots:
        allowed_timestamps.extend([float(shot.start_time), float(shot.end_time)])
    corpus_parts = []
    for event in events:
        if event.get("label"):
            corpus_parts.append(event["label"].lower())
        if event.get("text"):
            corpus_parts.append(event["text"].lower())
    corpus = "\n".join(corpus_parts)

    def _entity_grounded(entity: Any) -> bool:
        return (
            isinstance(entity, str)
            and bool(entity.strip())
            and entity.strip().lower() in corpus
        )

    for theme in payload.get("themes") or []:
        if not _entity_grounded(theme):
            errors.append(f"hallucinated_theme:{theme}")
    for entity in payload.get("entities") or []:
        if not _entity_grounded(entity):
            errors.append(f"hallucinated_entity:{entity}")

    clean_acts: List[Dict[str, Any]] = []
    for idx, act in enumerate(acts):
        if not isinstance(act, dict):
            errors.append(f"act_{idx}_not_an_object")
            continue
        narration = act.get("narration") or act.get("description")
        if not isinstance(narration, str) or not narration.strip():
            errors.append(f"act_{idx}_missing_narration")
        act_shot_ids = act.get("shot_ids")
        if not isinstance(act_shot_ids, list) or not act_shot_ids:
            errors.append(f"act_{idx}_missing_shot_ids")
            act_shot_ids = []
        for shot_id in act_shot_ids:
            if str(shot_id) not in shot_ids:
                errors.append(f"hallucinated_shot_id:{shot_id}")
        timestamps = act.get("timestamps")
        if timestamps is None and act.get("start_time") is not None:
            timestamps = [act.get("start_time")]
            if act.get("end_time") is not None:
                timestamps.append(act.get("end_time"))
        if not isinstance(timestamps, list) or not timestamps:
            errors.append(f"act_{idx}_missing_timestamps")
            timestamps = []
        clean_timestamps: List[float] = []
        for ts in timestamps:
            value = _as_float(ts)
            if value is None or not any(abs(value - allowed) <= 0.051 for allowed in allowed_timestamps):
                errors.append(f"hallucinated_timestamp:{ts}")
            else:
                clean_timestamps.append(value)
        entities = act.get("entities")
        if not isinstance(entities, list):
            errors.append(f"act_{idx}_missing_entities")
            entities = []
        for entity in entities:
            if not _entity_grounded(entity):
                errors.append(f"hallucinated_entity:{entity}")
        clean_acts.append({
            "act_number": idx + 1,
            "title": str(act.get("title") or f"Act {idx + 1}"),
            "narration": narration.strip() if isinstance(narration, str) else "",
            "description": narration.strip() if isinstance(narration, str) else "",
            "shot_ids": [str(s) for s in act_shot_ids],
            "timestamps": clean_timestamps,
            "start_time": min(clean_timestamps) if clean_timestamps else None,
            "end_time": max(clean_timestamps) if clean_timestamps else None,
            "entities": [str(e) for e in entities],
            "shot_count": len(act_shot_ids),
        })
    if errors:
        return None, errors
    narration_all = " ".join(a["narration"] for a in clean_acts)
    return {
        "title": title.strip(),
        "description": str(payload.get("description") or narration_all).strip(),
        "acts": clean_acts,
        "themes": [str(t) for t in (payload.get("themes") or [])],
        "entities": sorted({e for a in clean_acts for e in a["entities"]}),
    }, []


class StoryGeneratorService:
    """Generates multiple story candidates from analyzed media assets.
    
    Creates diverse story approaches based on available footage and analysis.
    Does not invent semantic content not present in Phase 3 analysis.
    """
    
    def __init__(self):
        self._knowledge_graph = get_knowledge_graph_service()
    
    async def generate_stories(
        self,
        project_id: uuid.UUID,
        max_candidates: int = 5,
    ) -> List[StoryCandidate]:
        """Generate multiple story candidates for a project."""
        async with database.async_session_maker() as db:
            # Verify project and get media with analysis
            project_result = await db.execute(select(Project).where(Project.id == project_id))
            project = project_result.scalar_one_or_none()
            if not project:
                raise ValueError(f"Project {project_id} not found")
            
            # Get media assets with complete analysis
            media_result = await db.execute(
                select(MediaAsset).where(MediaAsset.project_id == project_id)
            )
            media_assets = media_result.scalars().all()
            
            if not media_assets:
                raise ValueError("No media assets found for project")
            
            # Collect all analysis data
            all_shots = []
            all_scenes = []
            all_transcripts = []
            all_audio = []
            analysis_job_ids = []
            total_duration = 0.0
            
            for media in media_assets:
                # Shots
                shots_result = await db.execute(
                    select(VideoShot).where(VideoShot.media_asset_id == media.id).order_by(VideoShot.shot_index)
                )
                shots = shots_result.scalars().all()
                all_shots.extend(shots)
                
                # Scenes
                scenes_result = await db.execute(
                    select(VideoScene).where(VideoScene.media_asset_id == media.id).order_by(VideoScene.scene_index)
                )
                scenes = scenes_result.scalars().all()
                all_scenes.extend(scenes)
                
                # Transcripts
                transcript_result = await db.execute(
                    select(TranscriptSegment).where(TranscriptSegment.media_asset_id == media.id).order_by(TranscriptSegment.start_time)
                )
                transcripts = transcript_result.scalars().all()
                all_transcripts.extend(transcripts)
                
                # Audio
                # Latest row wins; tolerate duplicates from pre-fix re-runs
                audio_result = await db.execute(
                    select(AudioAnalysis)
                    .where(AudioAnalysis.media_asset_id == media.id)
                    .order_by(AudioAnalysis.created_at.desc())
                    .limit(1)
                )
                audio = audio_result.scalars().first()
                if audio:
                    all_audio.append(audio)
                
                # Analysis jobs
                jobs_result = await db.execute(
                    select(AnalysisJob).where(AnalysisJob.media_asset_id == media.id)
                )
                jobs = jobs_result.scalars().all()
                analysis_job_ids.extend([str(j.id) for j in jobs])  # Convert UUIDs to strings for JSON
                
                if media.duration:
                    total_duration += media.duration
            
            if not all_shots:
                raise ValueError("No analyzed shots available for story generation")
            
            # Build knowledge graph if not exists
            await self._knowledge_graph.build_graph(project_id)

            # Grounded perception evidence (defensive: [] when the
            # perception layer is absent/empty).  Transcript segments are
            # real evidence too, so they ground an LLM/deterministic draft
            # even before any perception run exists.
            perception_events = await load_perception_events(
                db, project_id, [m.id for m in media_assets]
            )
            grounded_events = list(perception_events)
            if not grounded_events and all_transcripts:
                grounded_events = [
                    event for event in (
                        normalize_perception_event(
                            {
                                "id": str(t.id), "kind": "transcript",
                                "label": t.speaker_id or "dialogue",
                                "text": t.text, "confidence": t.confidence,
                                "start_time": t.start_time, "end_time": t.end_time,
                                "media_asset_id": str(t.media_asset_id),
                                "model_name": "transcript_segments",
                            },
                            origin="transcript_segment",
                        )
                        for t in all_transcripts
                    ) if event
                ]
            perception_present = has_perception_events(perception_events)

            # Generate candidates using different structural approaches.
            # The grounded candidate (perception/LLM) leads when evidence
            # exists; structural candidates follow and are enriched with
            # the same real entities/texts/timestamps.
            candidates = []
            if grounded_events and max_candidates >= 1:
                candidates.append(await self._generate_grounded_candidate(
                    all_shots, grounded_events, perception_present,
                    total_duration, analysis_job_ids,
                ))

            candidates.append(self._generate_chronological(
                project_id, all_shots, all_scenes, all_transcripts,
                total_duration, analysis_job_ids
            ))
            candidates.append(self._generate_highlight_reel(
                project_id, all_shots, total_duration, analysis_job_ids
            ))
            if all_transcripts:
                candidates.append(self._generate_emotional_narrative(
                    project_id, all_shots, all_transcripts, total_duration, analysis_job_ids
                ))
            if all_scenes:
                candidates.append(self._generate_documentary(
                    project_id, all_shots, all_scenes, total_duration, analysis_job_ids
                ))
            if all_transcripts:
                candidates.append(self._generate_educational(
                    project_id, all_shots, all_transcripts, total_duration, analysis_job_ids
                ))

            for draft in candidates:
                self._enrich_draft_with_evidence(
                    draft, grounded_events, perception_present
                )
            
            # Persist all candidates
            persisted = []
            for i, draft in enumerate(candidates[:max_candidates]):
                # Persist source linkage in the narrative_arc JSON column
                # (no dedicated columns exist; avoids a migration).
                narrative_arc = dict(draft.narrative_arc or {})
                narrative_arc["source_shot_ids"] = [str(s) for s in draft.source_shot_ids]
                narrative_arc["source_media_asset_ids"] = [
                    str(m) for m in draft.source_media_asset_ids
                ]
                candidate = StoryCandidate(
                    project_id=project_id,
                    title=draft.title,
                    description=draft.description,
                    narrative_arc=narrative_arc,
                    estimated_duration=draft.estimated_duration,
                    confidence=draft.confidence,
                    status=StoryStatus.GENERATED,
                    source_analysis_job_ids=draft.source_analysis_job_ids,
                )
                db.add(candidate)
                await db.flush()
                persisted.append(candidate)
            
            await db.commit()
            return persisted
    
    async def _generate_grounded_candidate(
        self,
        shots: List[VideoShot],
        events: List[Dict[str, Any]],
        perception_present: bool,
        total_duration: float,
        analysis_job_ids: List[uuid.UUID],
    ) -> StoryCandidateDraft:
        """Lead candidate from real evidence.

        LLM story writing runs only when LLM_ENABLED + LLM_API_URL +
        LLM_MODEL are configured; its structured output must pass
        validate_llm_story() or the deterministic grounded candidate is
        used instead.  With the LLM off, no transport call is made at all.
        """
        llm_status = "disabled"
        if settings.LLM_ENABLED and not llm_configured():
            llm_status = "not_configured"
        if llm_configured():
            try:
                payload = await _call_llm(self._llm_story_prompt(events, shots))
            except Exception as exc:
                logger.info("LLM story writer failed, deterministic fallback: %s", exc)
                llm_status = f"error:{exc}"
            else:
                validated, errors = validate_llm_story(payload, events, shots)
                if validated is not None:
                    return self._draft_from_llm_story(
                        validated, events, shots, analysis_job_ids
                    )
                logger.info("LLM story rejected by grounding validation: %s", errors)
                llm_status = "rejected:" + ",".join(errors)
        draft = self._deterministic_grounded_draft(
            shots, events, perception_present, total_duration, analysis_job_ids
        )
        draft.narrative_arc["llm_status"] = llm_status
        if llm_status.startswith(("rejected:", "error:")):
            draft.narrative_arc["llm_fallback_reason"] = llm_status
        return draft

    def _llm_story_prompt(
        self, events: List[Dict[str, Any]], shots: List[VideoShot]
    ) -> str:
        grounded = {
            "events": [_event_public(e) for e in events[:200]],
            "shots": [
                {"shot_id": str(s.id), "start_time": s.start_time, "end_time": s.end_time}
                for s in shots
            ],
        }
        return (
            "You are a story editor. Write a story using ONLY the grounded "
            "evidence JSON below (real object detections, OCR text and "
            "transcript lines with timestamps). Do not invent entities, "
            "people, places, shot_ids or timestamps.\n"
            "Return a single JSON object with exactly this shape:\n"
            '{"title": str, "description": str, "themes": [str], "acts": ['
            '{"title": str, "narration": str, "shot_ids": [str], '
            '"timestamps": [number], "entities": [str]}]}\n'
            "Rules: every shot_id must be copied from shots; every timestamp "
            "must be copied exactly from an event start_time/end_time or a "
            "shot start_time/end_time; every entity and theme must be copied "
            "verbatim from an event label or appear verbatim in event text.\n"
            f"Grounded evidence JSON:\n{json.dumps(grounded)}"
        )

    def _draft_from_llm_story(
        self,
        validated: Dict[str, Any],
        events: List[Dict[str, Any]],
        shots: List[VideoShot],
        analysis_job_ids: List[uuid.UUID],
    ) -> StoryCandidateDraft:
        by_id = {str(s.id): s for s in shots}
        ordered_ids: List[str] = []
        for act in validated["acts"]:
            for shot_id in act["shot_ids"]:
                if shot_id not in ordered_ids:
                    ordered_ids.append(shot_id)
            act_events = [
                e for e in events
                if e.get("start_time") is not None
                and act["start_time"] is not None
                and act["start_time"] - 0.051 <= e["start_time"] <= (act["end_time"] or act["start_time"]) + 0.051
            ]
            act["perception_events"] = [_event_public(e) for e in act_events]
            act["duration"] = sum(
                (by_id[s].duration or 0) for s in act["shot_ids"] if s in by_id
            )
        source_shots = [by_id[s] for s in ordered_ids if s in by_id]
        themes = validated["themes"] or validated["entities"]
        narrative_arc = {
            "structure": StoryStructureType.PERCEPTION_GROUNDED.value,
            "mode": MODE_LLM_GROUNDED,
            "llm_status": "used_validated",
            "acts": validated["acts"],
            "themes": themes,
            "entities": validated["entities"],
            "tone": "grounded",
            "total_shots": len(source_shots),
            "perception_event_count": len(events),
            "grounded_texts": perception_texts(events),
        }
        return StoryCandidateDraft(
            title=validated["title"],
            description=validated["description"],
            narrative_arc=narrative_arc,
            structure_type=StoryStructureType.PERCEPTION_GROUNDED,
            themes=themes,
            tone="grounded",
            estimated_duration=sum(s.duration or 0 for s in source_shots),
            confidence=0.8,
            source_media_asset_ids=list({s.media_asset_id for s in source_shots}),
            source_shot_ids=[s.id for s in source_shots],
            source_analysis_job_ids=analysis_job_ids,
        )

    def _deterministic_grounded_draft(
        self,
        shots: List[VideoShot],
        events: List[Dict[str, Any]],
        perception_present: bool,
        total_duration: float,
        analysis_job_ids: List[uuid.UUID],
    ) -> StoryCandidateDraft:
        """Deterministic story built only from real detections/OCR/dialogue.

        Acts are grouped by the shot each event falls in (timeline order),
        cite the event timestamps, and quote real OCR/transcript text.
        """
        entities = perception_entities(events)
        texts = perception_texts(events)
        source_shots = _shots_for_events(events, shots) or list(shots)

        # Group events by containing shot; events without a shot/time go
        # into a single evidence act rather than being dropped or invented.
        groups: List[tuple[Optional[VideoShot], List[Dict[str, Any]]]] = []
        by_shot: Dict[str, List[Dict[str, Any]]] = {}
        unplaced: List[Dict[str, Any]] = []
        for event in events:
            placed = _shots_for_events([event], shots)
            if placed:
                by_shot.setdefault(str(placed[0].id), []).append(event)
            else:
                unplaced.append(event)
        shot_by_id = {str(s.id): s for s in shots}
        for shot_id in sorted(by_shot, key=lambda sid: shot_by_id[sid].start_time):
            groups.append((shot_by_id[shot_id], by_shot[shot_id]))
        if unplaced:
            groups.append((None, unplaced))
        if not groups:
            groups = [(None, list(events))]
        # Cap at five acts by merging the tail into the last act.
        if len(groups) > 5:
            head, tail = groups[:4], groups[4:]
            merged_events = [e for _, evs in tail for e in evs]
            groups = head + [(tail[0][0], merged_events)]

        role_names = ["Opening", "Development", "Climax", "Resolution"]
        acts: List[Dict[str, Any]] = []
        for idx, (shot, act_events) in enumerate(groups):
            act_entities = perception_entities(act_events, limit=4)
            act_texts = perception_texts(act_events, limit=3)
            timestamps = sorted({
                float(e[k]) for e in act_events for k in ("start_time", "end_time")
                if e.get(k) is not None
            })
            role = role_names[min(idx, len(role_names) - 1)] if len(groups) > 1 else "Story"
            headline = act_entities[0] if act_entities else (act_texts[0][:40] if act_texts else role)
            narration_bits = []
            for event in act_events[:4]:
                when = (
                    f"At {event['start_time']:.1f}s, "
                    if event.get("start_time") is not None else ""
                )
                if event.get("kind") == "object_detection" and event.get("label"):
                    narration_bits.append(f"{when}{event['label']} is detected.")
                elif event.get("text"):
                    narration_bits.append(f'{when}"{event["text"]}"')
                elif event.get("label"):
                    narration_bits.append(f"{when}{event['label']}.")
            acts.append({
                "act_number": idx + 1,
                "title": f"{role}: {headline}",
                "narration": " ".join(narration_bits),
                "description": " ".join(narration_bits),
                "start_time": timestamps[0] if timestamps else (shot.start_time if shot else None),
                "end_time": timestamps[-1] if timestamps else (shot.end_time if shot else None),
                "timestamps": timestamps,
                "duration": (shot.duration or 0) if shot else 0,
                "shot_ids": [str(shot.id)] if shot else [],
                "shot_count": 1 if shot else 0,
                "entities": act_entities,
                "texts": act_texts,
                "perception_events": [_event_public(e) for e in act_events],
            })

        mode = MODE_DETERMINISTIC_PERCEPTION if perception_present else MODE_DETERMINISTIC_SOURCE
        lead = entities[0] if entities else (texts[0][:40] if texts else "Grounded")
        description_bits = []
        if entities:
            description_bits.append(
                "Grounded in detected " + ", ".join(entities[:5]) + "."
            )
        if texts:
            description_bits.append(
                "Real on-screen/spoken text: " + "; ".join(f'"{t}"' for t in texts[:3]) + "."
            )
        confidences = [e["confidence"] for e in events if e.get("confidence") is not None]
        confidence = (
            max(0.3, min(0.95, sum(confidences) / len(confidences)))
            if confidences else 0.6
        )
        themes = entities + [t[:60] for t in texts if t[:60] not in entities]
        narrative_arc = {
            "structure": StoryStructureType.PERCEPTION_GROUNDED.value,
            "mode": mode,
            "acts": acts,
            "themes": themes,
            "entities": entities,
            "tone": "grounded",
            "total_shots": len(source_shots),
            "perception_event_count": len(events),
            "grounded_texts": texts,
        }
        return StoryCandidateDraft(
            title=f"{lead} — grounded story" if entities else "Grounded story from real evidence",
            description=" ".join(description_bits) or "Story built from real detected evidence.",
            narrative_arc=narrative_arc,
            structure_type=StoryStructureType.PERCEPTION_GROUNDED,
            themes=themes,
            tone="grounded",
            estimated_duration=sum(s.duration or 0 for s in source_shots) or total_duration,
            confidence=round(confidence, 3),
            source_media_asset_ids=list({s.media_asset_id for s in source_shots}),
            source_shot_ids=[s.id for s in source_shots],
            source_analysis_job_ids=analysis_job_ids,
        )

    def _enrich_draft_with_evidence(
        self,
        draft: StoryCandidateDraft,
        events: List[Dict[str, Any]],
        perception_present: bool,
    ) -> None:
        """Label every candidate's mode and attach real evidence to its acts.

        Structural candidates keep their shape, but their themes lead with
        real detected entities and each act cites the perception events
        (with timestamps) that fall inside it.  Without perception the
        mode stays deterministic_source_grounded, as before.
        """
        arc = draft.narrative_arc
        if arc.get("mode") == MODE_LLM_GROUNDED:
            return
        if not events:
            arc.setdefault("mode", MODE_DETERMINISTIC_SOURCE)
            arc.setdefault("perception_event_count", 0)
            arc.setdefault("llm_status", "disabled" if not settings.LLM_ENABLED else "no_grounded_events")
            return
        entities = perception_entities(events)
        texts = perception_texts(events)
        if arc.get("structure") != StoryStructureType.PERCEPTION_GROUNDED.value:
            arc["mode"] = (
                MODE_DETERMINISTIC_PERCEPTION if perception_present
                else MODE_DETERMINISTIC_SOURCE
            )
            merged_themes = entities + [
                t for t in (arc.get("themes") or []) if t not in entities
            ]
            arc["themes"] = merged_themes
            draft.themes = merged_themes
            if entities and entities[0].lower() not in (draft.description or "").lower():
                draft.description = (
                    (draft.description or "")
                    + f" Grounded in detected {', '.join(entities[:5])}."
                ).strip()
        arc.setdefault("entities", entities)
        arc.setdefault("grounded_texts", texts)
        arc.setdefault("perception_event_count", len(events))
        # Attach events to acts by act time range (cumulative durations
        # when an act carries no explicit start/end).
        cursor = 0.0
        for act in arc.get("acts") or []:
            if not isinstance(act, dict) or act.get("perception_events"):
                if isinstance(act, dict):
                    cursor = float(act.get("end_time") or cursor + float(act.get("duration") or 0))
                continue
            start = act.get("start_time")
            start = float(start) if start is not None else cursor
            end = act.get("end_time")
            end = float(end) if end is not None else start + float(act.get("duration") or 0)
            inside = [
                e for e in events
                if e.get("start_time") is not None and start <= e["start_time"] <= max(end, start)
            ]
            act.setdefault("start_time", start)
            act.setdefault("end_time", end)
            act["perception_events"] = [_event_public(e) for e in inside]
            act.setdefault("entities", perception_entities(inside, limit=4))
            act.setdefault("timestamps", sorted({
                float(e[k]) for e in inside for k in ("start_time", "end_time")
                if e.get(k) is not None
            }))
            cursor = end

    def _generate_chronological(
        self,
        project_id: uuid.UUID,
        shots: List[VideoShot],
        scenes: List[VideoScene],
        transcripts: List[TranscriptSegment],
        total_duration: float,
        analysis_job_ids: List[uuid.UUID],
    ) -> StoryCandidateDraft:
        """Generate a chronological story following the natural time order."""
        
        # Group shots by scenes for structure
        acts = []
        if scenes:
            for i, scene in enumerate(scenes):
                scene_shots = [s for s in shots if s.start_time >= scene.start_time and s.end_time <= scene.end_time]
                acts.append({
                    "act_number": i + 1,
                    "title": scene.label or f"Scene {scene.scene_index + 1}",
                    "duration": scene.end_time - scene.start_time,
                    "start_time": scene.start_time,
                    "end_time": scene.end_time,
                    "shot_count": len(scene_shots),
                    "description": scene.description,
                })
        else:
            # Single act for all shots
            acts.append({
                "act_number": 1,
                "title": "Full Sequence",
                "duration": total_duration,
                "start_time": min((s.start_time for s in shots), default=0.0),
                "end_time": max((s.end_time for s in shots), default=total_duration),
                "shot_count": len(shots),
            })
        
        narrative_arc = {
            "structure": StoryStructureType.CHRONOLOGICAL.value,
            "acts": acts,
            "themes": ["chronology", "natural flow"],
            "tone": "natural",
            "total_shots": len(shots),
        }
        
        return StoryCandidateDraft(
            title="Chronological Story",
            description="A natural chronological narrative following the original footage sequence.",
            narrative_arc=narrative_arc,
            structure_type=StoryStructureType.CHRONOLOGICAL,
            themes=["chronology", "natural flow"],
            tone="natural",
            estimated_duration=total_duration,
            confidence=0.8,
            source_media_asset_ids=list(set(s.media_asset_id for s in shots)),
            source_shot_ids=[s.id for s in shots],
            source_analysis_job_ids=analysis_job_ids,
        )
    
    def _generate_highlight_reel(
        self,
        project_id: uuid.UUID,
        shots: List[VideoShot],
        total_duration: float,
        analysis_job_ids: List[uuid.UUID],
    ) -> StoryCandidateDraft:
        """Generate a highlight reel from the best shots."""
        
        # Sort shots by duration and confidence (proxy for quality)
        scored_shots = []
        for s in shots:
            score = (s.duration if s.duration else 0) * (s.confidence or 0.5)
            scored_shots.append((s, score))
        
        scored_shots.sort(key=lambda x: x[1], reverse=True)
        
        # Take top 50% or at most 10 shots
        top_shots = [s for s, _ in scored_shots[:max(3, len(shots) // 2)]]
        highlight_duration = sum(s.duration or 0 for s in top_shots)
        
        narrative_arc = {
            "structure": StoryStructureType.HIGHLIGHT_REEL.value,
            "acts": [{
                "act_number": 1,
                "title": "Highlights",
                "duration": highlight_duration,
                "start_time": min((s.start_time for s in top_shots), default=0.0),
                "end_time": max((s.end_time for s in top_shots), default=highlight_duration),
                "shot_count": len(top_shots),
                "description": "Best moments from the footage",
            }],
            "themes": ["highlights", "best moments", "energy"],
            "tone": "energetic",
            "total_shots": len(top_shots),
        }
        
        return StoryCandidateDraft(
            title="Highlight Reel",
            description="An energetic compilation of the most engaging moments.",
            narrative_arc=narrative_arc,
            structure_type=StoryStructureType.HIGHLIGHT_REEL,
            themes=["highlights", "energy", "impact"],
            tone="energetic",
            estimated_duration=highlight_duration,
            confidence=0.7,
            source_media_asset_ids=list(set(s.media_asset_id for s in top_shots)),
            source_shot_ids=[s.id for s in top_shots],
            source_analysis_job_ids=analysis_job_ids,
        )
    
    def _generate_emotional_narrative(
        self,
        project_id: uuid.UUID,
        shots: List[VideoShot],
        transcripts: List[TranscriptSegment],
        total_duration: float,
        analysis_job_ids: List[uuid.UUID],
    ) -> StoryCandidateDraft:
        """Generate an emotional narrative based on speech content."""
        
        # Extract themes from transcript text
        themes = self._extract_themes_from_transcripts(transcripts)
        
        # Group shots near transcript segments
        narrated_shots = []
        for shot in shots:
            for ts in transcripts:
                if ts.start_time >= shot.start_time and ts.end_time <= shot.end_time:
                    narrated_shots.append(shot)
                    break
        
        if not narrated_shots:
            narrated_shots = shots[:len(shots) // 2]
        
        narrated_duration = sum(s.duration or 0 for s in narrated_shots)
        
        acts = [{
            "act_number": 1,
            "title": "Opening",
            "duration": narrated_duration * 0.3,
            "shot_count": max(1, len(narrated_shots) // 3),
        }, {
            "act_number": 2,
            "title": "Development",
            "duration": narrated_duration * 0.4,
            "shot_count": max(1, len(narrated_shots) // 3),
        }, {
            "act_number": 3,
            "title": "Resolution",
            "duration": narrated_duration * 0.3,
            "shot_count": max(1, len(narrated_shots) // 3),
        }]
        
        narrative_arc = {
            "structure": StoryStructureType.EMOTIONAL_NARRATIVE.value,
            "acts": acts,
            "themes": themes,
            "tone": "emotional",
            "total_shots": len(narrated_shots),
        }
        
        return StoryCandidateDraft(
            title="Emotional Narrative",
            description="A character-driven story built around spoken content and emotional beats.",
            narrative_arc=narrative_arc,
            structure_type=StoryStructureType.EMOTIONAL_NARRATIVE,
            themes=themes,
            tone="emotional",
            estimated_duration=narrated_duration,
            confidence=0.6,
            source_media_asset_ids=list(set(s.media_asset_id for s in narrated_shots)),
            source_shot_ids=[s.id for s in narrated_shots],
            source_analysis_job_ids=analysis_job_ids,
        )
    
    def _generate_documentary(
        self,
        project_id: uuid.UUID,
        shots: List[VideoShot],
        scenes: List[VideoScene],
        total_duration: float,
        analysis_job_ids: List[uuid.UUID],
    ) -> StoryCandidateDraft:
        """Generate a documentary-style story with scene-based structure."""
        
        acts = []
        for i, scene in enumerate(scenes):
            scene_shots = [s for s in shots if s.start_time >= scene.start_time and s.end_time <= scene.end_time]
            acts.append({
                "act_number": i + 1,
                "title": f"Chapter {i + 1}: {scene.label or f'Scene {scene.scene_index}'}",
                "duration": scene.end_time - scene.start_time,
                "start_time": scene.start_time,
                "end_time": scene.end_time,
                "shot_count": len(scene_shots),
                "description": scene.description,
            })
        
        narrative_arc = {
            "structure": StoryStructureType.DOCUMENTARY.value,
            "acts": acts,
            "themes": ["documentary", "structured", "informative"],
            "tone": "informative",
            "total_shots": len(shots),
        }
        
        return StoryCandidateDraft(
            title="Documentary Structure",
            description="An organized documentary-style narrative with clear chapter breaks.",
            narrative_arc=narrative_arc,
            structure_type=StoryStructureType.DOCUMENTARY,
            themes=["documentary", "structure", "information"],
            tone="informative",
            estimated_duration=total_duration,
            confidence=0.75,
            source_media_asset_ids=list(set(s.media_asset_id for s in shots)),
            source_shot_ids=[s.id for s in shots],
            source_analysis_job_ids=analysis_job_ids,
        )
    
    def _generate_educational(
        self,
        project_id: uuid.UUID,
        shots: List[VideoShot],
        transcripts: List[TranscriptSegment],
        total_duration: float,
        analysis_job_ids: List[uuid.UUID],
    ) -> StoryCandidateDraft:
        """Generate an educational/explainer style story."""
        
        # Extract key topics from transcripts
        topics = self._extract_topics_from_transcripts(transcripts)
        
        # Distribute shots across topics
        acts = []
        shots_per_topic = max(1, len(shots) // max(1, len(topics)))
        
        for i, topic in enumerate(topics):
            start_idx = i * shots_per_topic
            end_idx = min((i + 1) * shots_per_topic, len(shots))
            topic_shots = shots[start_idx:end_idx]
            topic_duration = sum(s.duration or 0 for s in topic_shots)
            
            acts.append({
                "act_number": i + 1,
                "title": f"Topic: {topic}",
                "duration": topic_duration,
                "shot_count": len(topic_shots),
                "description": f"Coverage of {topic}",
            })
        
        narrative_arc = {
            "structure": StoryStructureType.EDUCATIONAL.value,
            "acts": acts,
            "themes": topics,
            "tone": "educational",
            "total_shots": len(shots),
        }
        
        return StoryCandidateDraft(
            title="Educational Explainer",
            description="A structured educational narrative organized by key topics.",
            narrative_arc=narrative_arc,
            structure_type=StoryStructureType.EDUCATIONAL,
            themes=topics,
            tone="educational",
            estimated_duration=total_duration,
            confidence=0.65,
            source_media_asset_ids=list(set(s.media_asset_id for s in shots)),
            source_shot_ids=[s.id for s in shots],
            source_analysis_job_ids=analysis_job_ids,
        )
    
    def _extract_themes_from_transcripts(self, transcripts: List[TranscriptSegment]) -> List[str]:
        """Extract thematic keywords from transcript text."""
        # Simple keyword extraction - in production could use NLP
        text = " ".join(t.text.lower() for t in transcripts)
        themes = []
        
        # Common thematic keywords
        keyword_map = {
            "journey": ["journey", "travel", "adventure", "trip", "path"],
            "growth": ["grow", "learn", "develop", "improve", "change", "become"],
            "challenge": ["hard", "difficult", "challenge", "struggle", "overcome", "fight"],
            "success": ["win", "success", "achieve", "accomplish", "victory", "triumph"],
            "connection": ["together", "team", "friend", "family", "love", "community"],
            "discovery": ["discover", "find", "explore", "reveal", "uncover", "new"],
        }
        
        for theme, keywords in keyword_map.items():
            if any(kw in text for kw in keywords):
                themes.append(theme)
        
        return themes if themes else ["story", "narrative"]
    
    def _extract_topics_from_transcripts(self, transcripts: List[TranscriptSegment]) -> List[str]:
        """Extract educational topics from transcript text."""
        text = " ".join(t.text.lower() for t in transcripts)
        topics = []
        
        # Domain-specific topic keywords
        topic_keywords = {
            "technology": ["tech", "software", "code", "program", "computer", "ai", "digital"],
            "science": ["science", "research", "experiment", "data", "study", "analysis"],
            "business": ["business", "market", "customer", "product", "strategy", "revenue"],
            "design": ["design", "create", "build", "make", "prototype", "interface"],
            "education": ["teach", "learn", "student", "course", "lesson", "training"],
        }
        
        for topic, keywords in topic_keywords.items():
            if any(kw in text for kw in keywords):
                topics.append(topic)
        
        return topics if topics else ["general", "overview"]


# Singleton
_story_generator_service: Optional["StoryGeneratorService"] = None

def get_story_generator_service(): return StoryGeneratorService()

