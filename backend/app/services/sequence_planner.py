import uuid
from typing import Optional, List, Dict, Any
from dataclasses import dataclass

from collections import defaultdict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import database
from app.models import (
    Project,
    StoryCandidate,
    StoryShot,
    StoryShotRole,
    Timeline,
    TranscriptSegment,
    VideoShot,
)


@dataclass
class PlannedSequence:
    """Planned shot sequence for a story."""
    story_candidate_id: uuid.UUID
    story_shots: List[Dict[str, Any]]
    total_duration: float
    shot_count: int
    # "perception_salience" when hook/climax came from real perception
    # evidence, "positional" for the previous position-only assignment.
    mode: str = "positional"
    salience: Optional[Dict[str, Dict[str, Any]]] = None


def compute_shot_salience(
    shots: List[VideoShot],
    events: List[Dict[str, Any]],
    transcripts: Optional[List[TranscriptSegment]] = None,
) -> Dict[str, Dict[str, Any]]:
    """Per-shot perception salience from real evidence only.

    Score components (all from stored detections/OCR/dialogue, never
    invented): each object detection contributes 1 + confidence; OCR text
    presence contributes 2 + confidence (on-screen text is a strong hook
    signal); transcript/dialogue contributes 1.5 + confidence, plus the
    same for pre-existing transcript segments overlapping the shot.
    Events are attributed by shot_id first, else by media + timestamp
    overlap with the shot.
    """
    salience: Dict[str, Dict[str, Any]] = {
        str(shot.id): {
            "score": 0.0, "detections": 0, "ocr_texts": 0, "dialogue": 0,
            "entities": [], "texts": [],
        }
        for shot in shots
    }
    by_id = {str(s.id): s for s in shots}

    def _shot_for(event: Dict[str, Any]) -> Optional[VideoShot]:
        shot_id = event.get("shot_id")
        if shot_id and str(shot_id) in by_id:
            return by_id[str(shot_id)]
        start = event.get("start_time")
        if start is None:
            return None
        for shot in shots:
            if event.get("media_asset_id") and str(shot.media_asset_id) != str(event["media_asset_id"]):
                continue
            if shot.start_time <= start < shot.end_time:
                return shot
        return None

    for event in events or []:
        shot = _shot_for(event)
        if shot is None:
            continue
        entry = salience[str(shot.id)]
        confidence = event.get("confidence")
        confidence = 0.5 if confidence is None else max(0.0, min(1.0, float(confidence)))
        kind = str(event.get("kind") or "").lower()
        if kind == "object_detection" or (event.get("label") and not event.get("text")):
            entry["score"] += 1.0 + confidence
            entry["detections"] += 1
            if event.get("label") and event["label"] not in entry["entities"]:
                entry["entities"].append(event["label"])
        elif "ocr" in kind:
            entry["score"] += 2.0 + confidence
            entry["ocr_texts"] += 1
            if event.get("text") and event["text"] not in entry["texts"]:
                entry["texts"].append(event["text"])
        elif kind in ("transcript", "dialogue") or event.get("text"):
            entry["score"] += 1.5 + confidence
            entry["dialogue"] += 1
            if event.get("text") and event["text"] not in entry["texts"]:
                entry["texts"].append(event["text"])
    for segment in transcripts or []:
        for shot in shots:
            if str(shot.media_asset_id) != str(segment.media_asset_id):
                continue
            if segment.start_time < shot.end_time and segment.end_time > shot.start_time:
                entry = salience[str(shot.id)]
                # Perception transcript events already counted this line
                # when they carry the same text; avoid double-counting.
                if segment.text in entry["texts"]:
                    continue
                confidence = segment.confidence if segment.confidence is not None else 0.5
                entry["score"] += 1.5 + max(0.0, min(1.0, float(confidence)))
                entry["dialogue"] += 1
                if segment.text not in entry["texts"]:
                    entry["texts"].append(segment.text)
                break
    for entry in salience.values():
        entry["score"] = round(entry["score"], 3)
    return salience


def assign_salience_roles(
    story_shots: List[Dict[str, Any]],
    salience: Dict[str, Dict[str, Any]],
) -> bool:
    """Reassign hook/climax/resolution by perception salience, in place.

    Climax = most salient shot overall (ties: later position wins, so the
    peak lands late).  Hook = most salient shot in the first half other
    than the climax (falling back to the most salient remaining shot), so
    the opening carries real evidence instead of merely being first.
    Resolution = last shot unless it already holds hook/climax.  Shot
    order and selection are untouched.  Returns False (positional roles
    kept) when no shot has any perception salience.
    """
    if len(story_shots) < 2:
        return False
    scores = [
        float((salience.get(str(plan["video_shot_id"])) or {}).get("score") or 0.0)
        for plan in story_shots
    ]
    if not any(score > 0 for score in scores):
        return False
    climax_idx = max(range(len(scores)), key=lambda i: (scores[i], i))
    first_half = max(1, (len(story_shots) + 1) // 2)
    hook_candidates = [i for i in range(first_half) if i != climax_idx] or [
        i for i in range(len(story_shots)) if i != climax_idx
    ]
    hook_idx = max(hook_candidates, key=lambda i: (scores[i], -i))
    last_idx = len(story_shots) - 1
    for idx, plan in enumerate(story_shots):
        entry = salience.get(str(plan["video_shot_id"])) or {}
        if idx == climax_idx:
            plan["role"] = StoryShotRole.CLIMAX.value
            label = "climax"
        elif idx == hook_idx:
            plan["role"] = StoryShotRole.HOOK.value
            label = "hook"
        elif idx == last_idx:
            plan["role"] = StoryShotRole.RESOLUTION.value
            label = "resolution"
        else:
            plan["role"] = StoryShotRole.DEVELOPMENT.value
            label = "development"
        signals = []
        if entry.get("detections"):
            signals.append(f"{entry['detections']} detection(s)")
        if entry.get("ocr_texts"):
            signals.append(f"{entry['ocr_texts']} OCR text(s)")
        if entry.get("dialogue"):
            signals.append(f"{entry['dialogue']} dialogue line(s)")
        if entry.get("entities"):
            signals.append("entities: " + ", ".join(entry["entities"][:3]))
        plan["salience_score"] = scores[idx]
        plan["reasoning"] = (
            f"Perception salience {label}: score {scores[idx]:.2f}"
            + (f" ({'; '.join(signals)})" if signals else " (no perception evidence in this shot)")
        )
        if scores[idx] > 0:
            plan["confidence"] = max(float(plan.get("confidence") or 0.7), 0.85)
    return True


class SequencePlannerService:
    """Plans shot sequences for story candidates.
    
    Assigns narrative roles, orders shots, and creates the final sequence.
    Uses available analysis data to make informed decisions.
    """
    
    def __init__(self) -> None:
        self._default_confidence = 0.7
    
    async def plan_sequence(
        self,
        project_id: uuid.UUID,
        story_candidate_id: uuid.UUID,
    ) -> PlannedSequence:
        """Plan the shot sequence for a story candidate."""
        async with database.async_session_maker() as db:
            # Verify story candidate
            story_result = await db.execute(
                select(StoryCandidate).where(
                    StoryCandidate.id == story_candidate_id,
                    StoryCandidate.project_id == project_id,
                )
            )
            story = story_result.scalar_one_or_none()
            if not story:
                raise ValueError(f"Story candidate {story_candidate_id} not found in project {project_id}")
            
            # Get all shots for this project
            shots_result = await db.execute(
                select(VideoShot)
                .join(VideoShot.media_asset)
                .where(VideoShot.media_asset.has(project_id=project_id))
                .order_by(VideoShot.start_time)
            )
            all_shots = shots_result.scalars().all()
            
            if not all_shots:
                raise ValueError("No shots available for sequence planning")
            
            # Get transcript segments for narrative alignment
            transcripts_result = await db.execute(
                select(TranscriptSegment)
                .join(TranscriptSegment.media_asset)
                .where(TranscriptSegment.media_asset.has(project_id=project_id))
                .order_by(TranscriptSegment.start_time)
            )
            transcripts = transcripts_result.scalars().all()
            
            # Clear existing story shots for this candidate
            await db.execute(
                StoryShot.__table__.delete().where(StoryShot.story_candidate_id == story_candidate_id)
            )
            
            # Real perception evidence for salience-based roles (defensive:
            # [] when the perception layer is absent/empty, in which case
            # the positional role assignment below stands as before).
            from app.services.story_generator import (
                has_perception_events,
                load_perception_events,
            )

            perception_events = await load_perception_events(
                db, project_id, list({s.media_asset_id for s in all_shots})
            )
            salience = compute_shot_salience(all_shots, perception_events, transcripts)

            # Plan sequence based on story structure
            structure = story.narrative_arc.get("structure", "chronological") if story.narrative_arc else "chronological"

            if structure == "perception_grounded":
                planned = self._plan_grounded(story, all_shots, transcripts)
            elif structure == "chronological":
                planned = self._plan_chronological(story, all_shots, transcripts)
            elif structure == "highlight_reel":
                planned = self._plan_highlight_reel(story, all_shots, transcripts)
            elif structure == "emotional_narrative":
                planned = self._plan_emotional_narrative(story, all_shots, transcripts)
            elif structure == "documentary":
                planned = await self._plan_documentary(story, all_shots, transcripts, db)
            elif structure == "educational":
                planned = self._plan_educational(story, all_shots, transcripts)
            else:
                planned = self._plan_chronological(story, all_shots, transcripts)

            # Hook/climax by perception salience instead of pure position.
            # Only real perception events trigger this; transcript-only or
            # empty perception keeps the positional assignment.
            mode = "positional"
            if has_perception_events(perception_events) and assign_salience_roles(
                planned["story_shots"], salience
            ):
                mode = "perception_salience"

            # Persist story shots
            sequence_order = 0
            for shot_plan in planned["story_shots"]:
                story_shot = StoryShot(
                    story_candidate_id=story_candidate_id,
                    video_shot_id=shot_plan["video_shot_id"],
                    sequence_order=sequence_order,
                    start_time=shot_plan["start_time"],
                    end_time=shot_plan["end_time"],
                    role=StoryShotRole(shot_plan["role"]),
                    reasoning=shot_plan.get("reasoning"),
                    confidence=shot_plan.get("confidence", 0.7),
                )
                db.add(story_shot)
                sequence_order += 1
            
            await db.commit()
            
            return PlannedSequence(
                story_candidate_id=story_candidate_id,
                story_shots=planned["story_shots"],
                total_duration=planned["total_duration"],
                shot_count=len(planned["story_shots"]),
                mode=mode,
                salience=salience if mode == "perception_salience" else None,
            )

    def _plan_grounded(
        self,
        story: StoryCandidate,
        shots: List[VideoShot],
        transcripts: List[TranscriptSegment],
    ) -> Dict[str, Any]:
        """Plan a perception/LLM-grounded story in its acts' shot order.

        Shot order comes from the acts' shot_ids (falling back to the
        candidate's source_shot_ids, then all shots in time order); only
        real project shots are used.  Roles start positional and are
        reassigned by perception salience in plan_sequence().
        """
        arc = story.narrative_arc or {}
        by_id = {str(s.id): s for s in shots}
        ordered_ids: List[str] = []
        act_by_shot: Dict[str, Dict[str, Any]] = {}
        for act in arc.get("acts") or []:
            if not isinstance(act, dict):
                continue
            for shot_id in act.get("shot_ids") or []:
                if str(shot_id) in by_id and str(shot_id) not in ordered_ids:
                    ordered_ids.append(str(shot_id))
                    act_by_shot[str(shot_id)] = act
        if not ordered_ids:
            for shot_id in arc.get("source_shot_ids") or []:
                if str(shot_id) in by_id and str(shot_id) not in ordered_ids:
                    ordered_ids.append(str(shot_id))
        selected = [by_id[sid] for sid in ordered_ids] or list(shots)

        story_shots = []
        total_duration = 0.0
        for i, shot in enumerate(selected):
            if i == 0:
                role = StoryShotRole.HOOK
            elif i == len(selected) - 1 and len(selected) > 1:
                role = StoryShotRole.RESOLUTION
            elif i > 2 * len(selected) // 3:
                role = StoryShotRole.CLIMAX
            else:
                role = StoryShotRole.DEVELOPMENT
            act = act_by_shot.get(str(shot.id)) or {}
            reasoning = f"Grounded act: {act.get('title')}" if act.get("title") else (
                f"Grounded story position {i + 1}/{len(selected)}"
            )
            if act.get("entities"):
                reasoning += f" (entities: {', '.join(act['entities'][:3])})"
            story_shots.append({
                "video_shot_id": shot.id,
                "start_time": shot.start_time,
                "end_time": shot.end_time,
                "role": role.value,
                "reasoning": reasoning,
                "confidence": 0.85,
            })
            total_duration += shot.duration or 0
        return {"story_shots": story_shots, "total_duration": total_duration}
    
    def _plan_chronological(
        self,
        story: StoryCandidate,
        shots: List[VideoShot],
        transcripts: List[TranscriptSegment],
    ) -> Dict[str, Any]:
        """Plan chronological sequence - use all shots in time order."""
        
        # Map transcripts to shots for narrative context
        shot_transcripts = defaultdict(list)
        for ts in transcripts:
            for shot in shots:
                if ts.start_time >= shot.start_time and ts.end_time <= shot.end_time:
                    shot_transcripts[shot.id].append(ts)
        
        story_shots = []
        total_duration = 0.0
        
        for i, shot in enumerate(shots):
            # Assign role based on position
            if i == 0:
                role = StoryShotRole.HOOK
            elif i == len(shots) - 1:
                role = StoryShotRole.RESOLUTION
            elif i < len(shots) // 3:
                role = StoryShotRole.DEVELOPMENT
            elif i > 2 * len(shots) // 3:
                role = StoryShotRole.CLIMAX
            else:
                role = StoryShotRole.DEVELOPMENT
            
            # Check if shot has transcript content
            has_dialog = shot.id in shot_transcripts and len(shot_transcripts[shot.id]) > 0
            
            story_shots.append({
                "video_shot_id": shot.id,
                "start_time": shot.start_time,
                "end_time": shot.end_time,
                "role": role.value,
                "reasoning": f"Chronological position {i+1}/{len(shots)}" + (" with dialogue" if has_dialog else ""),
                "confidence": 0.8,
            })
            
            total_duration += shot.duration or 0
        
        return {"story_shots": story_shots, "total_duration": total_duration}
    
    def _plan_highlight_reel(
        self,
        story: StoryCandidate,
        shots: List[VideoShot],
        transcripts: List[TranscriptSegment],
    ) -> Dict[str, Any]:
        """Plan highlight reel - select best shots."""
        
        # Score shots
        scored = []
        for shot in shots:
            score = (shot.duration or 1) * (shot.confidence or 0.5)
            # Bonus for shots with dialogue
            has_dialog = any(
                ts.start_time >= shot.start_time and ts.end_time <= shot.end_time
                for ts in transcripts
            )
            if has_dialog:
                score *= 1.5
            scored.append((shot, score))
        
        scored.sort(key=lambda x: x[1], reverse=True)
        
        # Take top shots
        top_shots = [s for s, _ in scored[:max(3, len(shots) // 2)]]
        
        # Sort selected shots by original time order
        top_shots.sort(key=lambda s: s.start_time)
        
        story_shots = []
        total_duration = 0.0
        
        for i, shot in enumerate(top_shots):
            if i == 0:
                role = StoryShotRole.HOOK
            elif i == len(top_shots) - 1:
                role = StoryShotRole.RESOLUTION
            else:
                role = StoryShotRole.CLIMAX if i < len(top_shots) * 0.5 else StoryShotRole.DEVELOPMENT
            
            story_shots.append({
                "video_shot_id": shot.id,
                "start_time": shot.start_time,
                "end_time": shot.end_time,
                "role": role.value,
                "reasoning": f"Highlight selection rank {i+1} (quality score: {scored[i][1]:.2f})",
                "confidence": 0.85,
            })
            
            total_duration += shot.duration or 0
        
        return {"story_shots": story_shots, "total_duration": total_duration}
    
    def _plan_emotional_narrative(
        self,
        story: StoryCandidate,
        shots: List[VideoShot],
        transcripts: List[TranscriptSegment],
    ) -> Dict[str, Any]:
        """Plan emotional three-act structure."""
        
        # Find shots with strong transcript content
        emotional_shots = []
        for shot in shots:
            shot_transcripts = [
                ts for ts in transcripts
                if ts.start_time >= shot.start_time and ts.end_time <= shot.end_time
            ]
            if shot_transcripts:
                # Score by transcript confidence and length
                text_length = sum(len(ts.text) for ts in shot_transcripts)
                avg_conf = sum(ts.confidence or 0 for ts in shot_transcripts) / len(shot_transcripts)
                score = text_length * avg_conf
                emotional_shots.append((shot, score, shot_transcripts))
        
        emotional_shots.sort(key=lambda x: x[1], reverse=True)
        
        # If not enough emotional shots, supplement with regular shots
        if len(emotional_shots) < 3:
            other_shots = [s for s in shots if s not in [e[0] for e in emotional_shots]]
            emotional_shots.extend([(s, 0, []) for s in other_shots])
        
        story_shots = []
        total_duration = 0.0
        
        # Three-act structure
        acts = [
            ("opening", StoryShotRole.HOOK, 0.3),
            ("development", StoryShotRole.DEVELOPMENT, 0.4),
            ("climax", StoryShotRole.CLIMAX, 0.2),
            ("resolution", StoryShotRole.RESOLUTION, 0.1),
        ]
        
        act_idx = 0
        shots_per_act = max(1, len(emotional_shots) // len(acts))
        
        for i, (shot, score, ts_list) in enumerate(emotional_shots):
            # Move to next act when we've allocated enough shots
            if i >= (act_idx + 1) * shots_per_act and act_idx < len(acts) - 1:
                act_idx += 1
            
            role = acts[act_idx][1]
            
            has_dialog = len(ts_list) > 0
            
            story_shots.append({
                "video_shot_id": shot.id,
                "start_time": shot.start_time,
                "end_time": shot.end_time,
                "role": role.value,
                "reasoning": f"Emotional {acts[act_idx][0]}: {'with dialogue' if has_dialog else 'visual'}"
                           f" (act {act_idx+1}/{len(acts)})",
                "confidence": 0.75 if has_dialog else 0.6,
            })
            
            total_duration += shot.duration or 0
        
        return {"story_shots": story_shots, "total_duration": total_duration}
    
    async def _plan_documentary(
        self,
        story: StoryCandidate,
        shots: List[VideoShot],
        transcripts: List[TranscriptSegment],
        db: AsyncSession,
    ) -> Dict[str, Any]:
        """Plan documentary - structured by scenes."""
        
        # Get scenes for this project
        from app.models import VideoScene
        scenes_result = await db.execute(
            select(VideoScene)
            .join(VideoScene.media_asset)
            .where(VideoScene.media_asset.has(project_id=story.project_id))
            .order_by(VideoScene.scene_index)
        )
        scenes = scenes_result.scalars().all()
        
        story_shots = []
        total_duration = 0.0
        
        for scene_idx, scene in enumerate(scenes):
            scene_shots = [
                s for s in shots
                if s.start_time >= scene.start_time and s.end_time <= scene.end_time
            ]
            
            if not scene_shots:
                continue
            
            for shot_idx, shot in enumerate(scene_shots):
                if scene_idx == 0 and shot_idx == 0:
                    role = StoryShotRole.HOOK
                elif scene_idx == len(scenes) - 1 and shot_idx == len(scene_shots) - 1:
                    role = StoryShotRole.RESOLUTION
                else:
                    role = StoryShotRole.DEVELOPMENT
                
                story_shots.append({
                    "video_shot_id": shot.id,
                    "start_time": shot.start_time,
                    "end_time": shot.end_time,
                    "role": role.value,
                    "reasoning": f"Documentary scene {scene_idx+1}: {scene.label or f'Scene {scene.scene_index}'}",
                    "confidence": 0.75,
                })
                
                total_duration += shot.duration or 0
        
        return {"story_shots": story_shots, "total_duration": total_duration}
    
    def _plan_educational(
        self,
        story: StoryCandidate,
        shots: List[VideoShot],
        transcripts: List[TranscriptSegment],
    ) -> Dict[str, Any]:
        """Plan educational - structured by topics."""
        
        # Extract topics from narrative arc
        topics = story.narrative_arc.get("themes", []) if story.narrative_arc else []
        if not topics:
            topics = ["overview", "details", "summary"]
        
        # Distribute shots across topics
        shots_per_topic = max(1, len(shots) // len(topics))
        
        story_shots = []
        total_duration = 0.0
        
        for topic_idx, topic in enumerate(topics):
            start = topic_idx * shots_per_topic
            end = min((topic_idx + 1) * shots_per_topic, len(shots))
            topic_shots = shots[start:end]
            
            for i, shot in enumerate(topic_shots):
                if topic_idx == 0 and i == 0:
                    role = StoryShotRole.HOOK
                elif topic_idx == len(topics) - 1 and i == len(topic_shots) - 1:
                    role = StoryShotRole.RESOLUTION
                else:
                    role = StoryShotRole.DEVELOPMENT
                
                story_shots.append({
                    "video_shot_id": shot.id,
                    "start_time": shot.start_time,
                    "end_time": shot.end_time,
                    "role": role.value,
                    "reasoning": f"Educational topic {topic_idx+1}: {topic} (shot {i+1}/{len(topic_shots)})",
                    "confidence": 0.7,
                })
                
                total_duration += shot.duration or 0
        
        return {"story_shots": story_shots, "total_duration": total_duration}




# Singleton
_sequence_planner_service: Optional["SequencePlannerService"] = None


def get_sequence_planner_service(): return SequencePlannerService()

