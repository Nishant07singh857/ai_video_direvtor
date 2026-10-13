from __future__ import annotations

import copy
import logging
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

from app.core.timeline import normalize_timeline
from app.models.editing import EditOperationType
from app.services.nlp_editor import StructuredEditOperation

logger = logging.getLogger(__name__)

FILLER_WORDS = {"um", "uh", "ah", "like", "you know", "so", "actually", "basically"}


class TranscriptCutResult(BaseModel):
    cut_start: float
    cut_end: float
    cut_duration: float
    deleted_text: Optional[str] = None
    operations: List[StructuredEditOperation] = Field(default_factory=list)
    modified_timeline: Dict[str, Any] = Field(default_factory=dict)
    message: str = ""


class TranscriptEditorService:
    """Phase 9: Transcript-Based Video Editing.
    
    Allows deletion of words, sentences, or time ranges from a transcript.
    Generates timeline CUT / SPLIT / DELETE operations and ripple-edits
    the timeline JSON to seamlessly remove the corresponding video segment.
    """

    def generate_delete_operations(
        self,
        deleted_segments: List[Dict[str, float]],
        target_item_id: Optional[str] = None
    ) -> List[StructuredEditOperation]:
        """Generate EDL structures to delete specific sections."""
        operations = []
        if not deleted_segments:
            return operations

        sorted_segments = sorted(deleted_segments, key=lambda x: x["start_time"])
        merged_segments = [dict(sorted_segments[0])]

        for current in sorted_segments[1:]:
            previous = merged_segments[-1]
            if current["start_time"] <= previous["end_time"]:
                previous["end_time"] = max(previous["end_time"], current["end_time"])
            else:
                merged_segments.append(dict(current))

        for seg in merged_segments:
            op = StructuredEditOperation(
                target_item_id=target_item_id,
                operation_type=EditOperationType.DELETE,
                parameters={
                    "start_time": seg["start_time"],
                    "end_time": seg["end_time"],
                    "duration": seg["end_time"] - seg["start_time"],
                }
            )
            operations.append(op)

        return operations

    def cut_range(
        self,
        timeline: Dict[str, Any],
        start_time: float,
        end_time: float,
        deleted_text: Optional[str] = None,
    ) -> TranscriptCutResult:
        """Cut a time segment [start_time, end_time] from the timeline and ripple edit."""
        if start_time < 0:
            start_time = 0.0
        if end_time <= start_time:
            return TranscriptCutResult(
                cut_start=start_time,
                cut_end=end_time,
                cut_duration=0.0,
                deleted_text=deleted_text,
                modified_timeline=normalize_timeline(timeline),
                message="Cut range is empty or invalid.",
            )

        cut_duration = end_time - start_time
        norm_timeline = normalize_timeline(timeline)
        revised = copy.deepcopy(norm_timeline)
        operations: List[StructuredEditOperation] = []

        for track in revised.get("tracks", []):
            if track.get("type") not in ("video", "audio"):
                continue

            clips = sorted(track.get("clips", []), key=lambda x: x.get("timeline_start", 0.0))
            new_clips: List[Dict[str, Any]] = []

            for clip in clips:
                c_start = clip.get("timeline_start", 0.0)
                c_end = clip.get("timeline_end", c_start + clip.get("timeline_duration", 0.0))
                c_id = clip.get("id", "clip")

                # Case 1: Clip ends before cut start -> Unchanged
                if c_end <= start_time:
                    new_clips.append(clip)

                # Case 2: Clip starts after cut end -> Shift backward by cut_duration (ripple)
                elif c_start >= end_time:
                    shifted_clip = copy.deepcopy(clip)
                    shifted_clip["timeline_start"] = max(0.0, c_start - cut_duration)
                    shifted_clip["timeline_end"] = max(0.0, c_end - cut_duration)
                    new_clips.append(shifted_clip)
                    operations.append(
                        StructuredEditOperation(
                            target_item_id=c_id,
                            operation_type=EditOperationType.MOVE,
                            parameters={"shift": -cut_duration, "new_start": shifted_clip["timeline_start"]},
                        )
                    )

                # Case 3: Clip completely inside cut range -> Delete entirely
                elif c_start >= start_time and c_end <= end_time:
                    operations.append(
                        StructuredEditOperation(
                            target_item_id=c_id,
                            operation_type=EditOperationType.DELETE,
                            parameters={"deleted_duration": c_end - c_start},
                        )
                    )

                # Case 4: Cut is strictly inside clip -> Split into left and right parts
                elif c_start < start_time and c_end > end_time:
                    # Part 1: before cut
                    part1 = copy.deepcopy(clip)
                    part1_dur = start_time - c_start
                    part1["timeline_end"] = start_time
                    part1["timeline_duration"] = part1_dur
                    part1["source_end"] = part1.get("source_start", 0.0) + part1_dur
                    new_clips.append(part1)

                    # Part 2: after cut (shifted)
                    part2 = copy.deepcopy(clip)
                    part2_id = f"{c_id}_post"
                    part2["id"] = part2_id
                    part2_dur = c_end - end_time
                    part2["timeline_start"] = start_time
                    part2["timeline_end"] = start_time + part2_dur
                    part2["timeline_duration"] = part2_dur
                    part2["source_start"] = part1["source_end"] + cut_duration
                    part2["source_end"] = part2["source_start"] + part2_dur
                    new_clips.append(part2)

                    operations.append(
                        StructuredEditOperation(
                            target_item_id=c_id,
                            operation_type=EditOperationType.SPLIT,
                            parameters={
                                "split_start": start_time,
                                "split_end": end_time,
                                "cut_duration": cut_duration,
                            },
                        )
                    )

                # Case 5: Cut overlaps tail of clip (clip starts before cut, ends inside cut)
                elif c_start < start_time and c_end <= end_time:
                    trimmed = copy.deepcopy(clip)
                    trimmed_dur = start_time - c_start
                    trimmed["timeline_end"] = start_time
                    trimmed["timeline_duration"] = trimmed_dur
                    trimmed["source_end"] = trimmed.get("source_start", 0.0) + trimmed_dur
                    new_clips.append(trimmed)

                    operations.append(
                        StructuredEditOperation(
                            target_item_id=c_id,
                            operation_type=EditOperationType.TRIM,
                            parameters={"trim_end": start_time},
                        )
                    )

                # Case 6: Cut overlaps head of clip (clip starts inside cut, ends after cut)
                elif c_start >= start_time and c_end > end_time:
                    trimmed = copy.deepcopy(clip)
                    overlap = end_time - c_start
                    trimmed_dur = c_end - end_time
                    trimmed["timeline_start"] = start_time
                    trimmed["timeline_end"] = start_time + trimmed_dur
                    trimmed["timeline_duration"] = trimmed_dur
                    trimmed["source_start"] = trimmed.get("source_start", 0.0) + overlap
                    new_clips.append(trimmed)

                    operations.append(
                        StructuredEditOperation(
                            target_item_id=c_id,
                            operation_type=EditOperationType.TRIM,
                            parameters={"trim_start": end_time},
                        )
                    )

            track["clips"] = new_clips

        normalized_timeline = normalize_timeline(revised)

        msg = f"Cut {cut_duration:.2f}s (from {start_time:.2f}s to {end_time:.2f}s) from timeline."
        if deleted_text:
            msg = f"Removed '{deleted_text}' ({cut_duration:.2f}s) from timeline."

        return TranscriptCutResult(
            cut_start=start_time,
            cut_end=end_time,
            cut_duration=cut_duration,
            deleted_text=deleted_text,
            operations=operations,
            modified_timeline=normalized_timeline,
            message=msg,
        )

    def cut_words_or_text(
        self,
        timeline: Dict[str, Any],
        transcript_words: List[Dict[str, Any]],
        start_word_index: int,
        end_word_index: int,
    ) -> TranscriptCutResult:
        """Cut word range [start_word_index, end_word_index] inclusive based on timestamped word tokens."""
        if not transcript_words or start_word_index < 0 or start_word_index >= len(transcript_words):
            return TranscriptCutResult(
                cut_start=0.0,
                cut_end=0.0,
                cut_duration=0.0,
                modified_timeline=normalize_timeline(timeline),
                message="No valid word tokens found for cut.",
            )

        end_word_index = min(len(transcript_words) - 1, max(start_word_index, end_word_index))
        selected_words = transcript_words[start_word_index: end_word_index + 1]

        start_time = float(selected_words[0].get("start", selected_words[0].get("start_time", 0.0)))
        end_time = float(selected_words[-1].get("end", selected_words[-1].get("end_time", start_time + 0.5)))
        deleted_text = " ".join(w.get("word", w.get("text", "")) for w in selected_words)

        return self.cut_range(timeline, start_time, end_time, deleted_text=deleted_text)


_transcript_editor_service: Optional[TranscriptEditorService] = None


def get_transcript_editor_service() -> TranscriptEditorService:
    global _transcript_editor_service
    if _transcript_editor_service is None:
        _transcript_editor_service = TranscriptEditorService()
    return _transcript_editor_service
