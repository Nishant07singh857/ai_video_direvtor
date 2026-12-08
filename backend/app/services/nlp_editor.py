from __future__ import annotations

import copy
import json
import logging
import re
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

from app.core.timeline import normalize_timeline
from app.models.editing import EditOperationType
from app.services.swarm_orchestrator import BaseVideoAgent

try:
    from app.services.ai_memory import get_ai_context, record_edit_pattern
except ImportError:
    from backend.app.services.ai_memory import get_ai_context, record_edit_pattern

logger = logging.getLogger(__name__)


# --- Models ---

class EditIntent(BaseModel):
    intent_type: str = Field(
        default="unknown",
        description="General category: shorten, speed_up, remove_content, transition, rearrange, filter, style, unknown"
    )
    description: str = Field(default="", description="Detailed description of what the user wants to achieve")
    target_elements: List[str] = Field(
        default_factory=list,
        description="Keywords or descriptions of affected elements"
    )


class StructuredEditOperation(BaseModel):
    target_item_id: Optional[str] = Field(default=None, description="Clip ID to modify")
    operation_type: EditOperationType = Field(description="One of: trim, split, delete, move, add")
    parameters: Dict[str, Any] = Field(default_factory=dict, description="Parameters for the operation")


class JsonPatchOperation(BaseModel):
    op: str = Field(description="RFC 6902 op: add, remove, replace, move, copy, test")
    path: str = Field(description="JSON Pointer path, e.g. /tracks/0/clips/1/properties/speed")
    value: Optional[Any] = Field(default=None, description="Value for add/replace")
    from_path: Optional[str] = Field(default=None, alias="from", description="Source path for move/copy")


class NLPEditResult(BaseModel):
    command: str
    intent: EditIntent
    operations: List[StructuredEditOperation] = Field(default_factory=list)
    json_patch: List[Dict[str, Any]] = Field(default_factory=list)
    modified_timeline: Dict[str, Any] = Field(default_factory=dict)
    message: str = ""


# --- RFC 6902 Patch Helper ---

def apply_rfc6902_patch(doc: Dict[str, Any], patch_operations: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Apply standard RFC 6902 JSON patch operations to a dictionary."""
    result = copy.deepcopy(doc)

    for op in patch_operations:
        action = op.get("op")
        path_str = op.get("path", "")
        value = op.get("value")

        if not path_str.startswith("/"):
            continue

        parts = [p.replace("~1", "/").replace("~0", "~") for p in path_str.strip("/").split("/")]
        if not parts or parts == [""]:
            if action == "replace":
                return copy.deepcopy(value)
            continue

        try:
            curr = result
            for i, part in enumerate(parts[:-1]):
                if isinstance(curr, list):
                    idx = int(part)
                    curr = curr[idx]
                elif isinstance(curr, dict):
                    if part not in curr:
                        curr[part] = {}
                    curr = curr[part]

            last_part = parts[-1]
            if action == "add" or action == "replace":
                if isinstance(curr, list):
                    if last_part == "-":
                        curr.append(value)
                    else:
                        idx = int(last_part)
                        if action == "add" and idx < len(curr):
                            curr.insert(idx, value)
                        elif idx < len(curr):
                            curr[idx] = value
                        else:
                            curr.append(value)
                elif isinstance(curr, dict):
                    curr[last_part] = value

            elif action == "remove":
                if isinstance(curr, list):
                    idx = int(last_part)
                    if 0 <= idx < len(curr):
                        curr.pop(idx)
                elif isinstance(curr, dict):
                    curr.pop(last_part, None)

        except Exception as exc:
            logger.warning("Failed to apply patch %s: %s", op, exc)

    return result


# --- Service ---

class NLPEditorService(BaseVideoAgent):
    """Natural Language Video Editor Service.
    
    Translates user requests into structured Edit Decision List (EDL) operations
    and RFC 6902 JSON patch operations for the timeline.
    """

    def __init__(self):
        super().__init__()

    async def process_command(
        self,
        user_request: str,
        timeline: Dict[str, Any],
        user_id: str = "default",
        db: Optional[Any] = None,
    ) -> NLPEditResult:
        norm_timeline = normalize_timeline(timeline)
        before_timeline_json = copy.deepcopy(norm_timeline)

        # 1. Fetch AI memory context
        try:
            memory_context = await get_ai_context(user_id=user_id, db=db)
        except Exception as exc:
            logger.warning("Failed to get AI memory context: %s", exc)
            memory_context = ""
        
        # 2. First run deterministic rule-based parser for high precision
        rule_result = self._parse_with_rules(user_request, norm_timeline)

        # 3. If LLM is available, consult LLM for complex semantic reasoning
        llm_result: Optional[NLPEditResult] = None
        try:
            prompt = self._build_prompt(user_request, norm_timeline, memory_context=memory_context)
            response = await self.call_llm(prompt)
            if response and isinstance(response, dict) and "json_patch" in response:
                llm_intent = EditIntent(**response.get("intent", {}))
                llm_ops = []
                for raw_op in response.get("operations", []):
                    try:
                        raw_op["operation_type"] = EditOperationType(raw_op["operation_type"].lower())
                        llm_ops.append(StructuredEditOperation(**raw_op))
                    except Exception:
                        pass
                
                patches = response.get("json_patch", [])
                patched_timeline = apply_rfc6902_patch(norm_timeline, patches)
                normalized_patched = normalize_timeline(patched_timeline)

                llm_result = NLPEditResult(
                    command=user_request,
                    intent=llm_intent,
                    operations=llm_ops,
                    json_patch=patches,
                    modified_timeline=normalized_patched,
                    message=response.get("message", "Edit applied successfully via LLM."),
                )
        except Exception as exc:
            logger.info("NLP Editor LLM call skipped or failed, using rule-based parser: %s", exc)

        # 4. If LLM produced a valid result, return it; otherwise return rule result
        final_result = (
            llm_result
            if (llm_result and (llm_result.json_patch or llm_result.operations))
            else rule_result
        )

        # 5. After successfully applying an NL command, record edit pattern
        if final_result and (final_result.json_patch or final_result.operations or final_result.modified_timeline):
            try:
                await record_edit_pattern(
                    user_id=user_id,
                    edit_type="nl_command",
                    before_json=before_timeline_json,
                    after_json=final_result.modified_timeline,
                    db=db,
                )
            except Exception as exc:
                logger.warning("Failed to record NL command edit pattern: %s", exc)

        return final_result

    def _parse_with_rules(self, command: str, timeline: Dict[str, Any]) -> NLPEditResult:
        cmd = command.lower().strip()
        patches: List[Dict[str, Any]] = []
        operations: List[StructuredEditOperation] = []
        intent_type = "unknown"
        description = command
        targets: List[str] = []
        msg = "Edit applied."

        tracks = timeline.get("tracks", [])

        # Pattern 1: "make the first X seconds faster" or "Make clip c1 2x faster"
        speed_match = re.search(r"(?:make|speed up)\s+(?:the\s+)?first\s+(\d+(?:\.\d+)?)\s*(?:seconds|s)\s*(?:faster|up)?", cmd)
        if not speed_match:
            speed_match = re.search(r"(?:faster|speed up)\s+(?:the\s+)?first\s+(\d+(?:\.\d+)?)\s*(?:seconds|s)", cmd)
        clip_speed_match = re.search(r"(?:make|set|speed up)\s+(?:clip\s+)?([a-z0-9_-]+)\s+(?:to\s+)?(\d+(?:\.\d+)?)\s*x\s*(?:faster|speed)?", cmd)

        if clip_speed_match:
            target_clip_id = clip_speed_match.group(1)
            factor = float(clip_speed_match.group(2))
            if factor <= 0:
                factor = 1.5
            intent_type = "speed_up"
            description = f"Change speed of clip {target_clip_id} to {factor}x"
            targets.append(target_clip_id)

            for t_idx, track in enumerate(tracks):
                for c_idx, clip in enumerate(track.get("clips", [])):
                    cid = str(clip.get("id", ""))
                    if cid.lower() == target_clip_id or f"clip-{target_clip_id}" == cid.lower():
                        patches.append({
                            "op": "add",
                            "path": f"/tracks/{t_idx}/clips/{c_idx}/properties/speed",
                            "value": factor,
                        })
                        curr_dur = float(clip.get("timeline_duration", 1.0) or 1.0)
                        new_dur = round(curr_dur / factor, 3)
                        patches.append({
                            "op": "replace",
                            "path": f"/tracks/{t_idx}/clips/{c_idx}/timeline_duration",
                            "value": new_dur,
                        })
                        operations.append(StructuredEditOperation(
                            target_item_id=cid,
                            operation_type=EditOperationType.TRIM,
                            parameters={"speed": factor, "new_duration": new_dur},
                        ))
            msg = f"Adjusted clip {target_clip_id} speed to {factor}x." if operations else f"Clip '{target_clip_id}' not found on timeline."

        elif speed_match:
            seconds_limit = float(speed_match.group(1))
            intent_type = "speed_up"
            description = f"Speed up footage within first {seconds_limit} seconds by 1.5x"
            targets.append(f"0-{seconds_limit}s")

            for t_idx, track in enumerate(tracks):
                if track.get("type") == "video":
                    for c_idx, clip in enumerate(track.get("clips", [])):
                        start = clip.get("timeline_start", 0.0)
                        if start < seconds_limit:
                            clip_id = clip.get("id")
                            patches.append({
                                "op": "add",
                                "path": f"/tracks/{t_idx}/clips/{c_idx}/properties/speed",
                                "value": 1.5,
                            })
                            # Shorten timeline duration to reflect 1.5x speed
                            curr_dur = clip.get("timeline_duration", 1.0)
                            new_dur = round(curr_dur / 1.5, 3)
                            patches.append({
                                "op": "replace",
                                "path": f"/tracks/{t_idx}/clips/{c_idx}/timeline_duration",
                                "value": new_dur,
                            })
                            operations.append(StructuredEditOperation(
                                target_item_id=clip_id,
                                operation_type=EditOperationType.TRIM,
                                parameters={"speed": 1.5, "new_duration": new_dur},
                            ))
            msg = f"Accelerated clips in the first {seconds_limit} seconds to 1.5x speed."

        # Pattern 2: "add a crossfade between clip X and Y" / "add transition between clip X and Y"
        elif "crossfade" in cmd or "transition" in cmd:
            intent_type = "transition"
            trans_match = re.search(r"clip\s+(\d+)\s+and\s+(\d+)", cmd)
            clip1_num = int(trans_match.group(1)) if trans_match else 1
            clip2_num = int(trans_match.group(2)) if trans_match else 2
            description = f"Add crossfade transition between clip {clip1_num} and {clip2_num}"
            targets.extend([f"clip {clip1_num}", f"clip {clip2_num}"])

            for t_idx, track in enumerate(tracks):
                if track.get("type") == "video":
                    clips = track.get("clips", [])
                    # Find clip by 1-based index or position
                    idx_to_target = max(0, min(len(clips) - 1, clip2_num - 1))
                    if clips:
                        target_clip = clips[idx_to_target]
                        patches.append({
                            "op": "add",
                            "path": f"/tracks/{t_idx}/clips/{idx_to_target}/transition",
                            "value": {
                                "type": "crossfade",
                                "duration": 1.0,
                                "with_previous_clip": clips[max(0, idx_to_target - 1)].get("id"),
                            },
                        })
                        operations.append(StructuredEditOperation(
                            target_item_id=target_clip.get("id"),
                            operation_type=EditOperationType.MOVE,
                            parameters={"transition": "crossfade", "duration": 1.0},
                        ))
            msg = f"Added crossfade transition between clip {clip1_num} and clip {clip2_num}."

        # Pattern 3: "remove all clips with low sharpness score" / "remove blurry"
        elif "sharpness" in cmd or "blurry" in cmd or "low quality" in cmd:
            intent_type = "remove_content"
            description = "Remove all clips with low sharpness score or blurry rating"
            targets.append("low sharpness clips")

            for t_idx, track in enumerate(tracks):
                if track.get("type") == "video":
                    clips = track.get("clips", [])
                    # Reverse iteration to preserve index validity for remove
                    for c_idx in range(len(clips) - 1, -1, -1):
                        clip = clips[c_idx]
                        props = clip.get("properties", {})
                        sharpness = props.get("sharpness_score", 1.0)
                        label = props.get("sharpness_label", "sharp")
                        quality = props.get("quality", "high")

                        # If explicitly marked low sharpness or blurry
                        if sharpness < 0.4 or label == "blurry" or quality == "low":
                            patches.append({
                                "op": "remove",
                                "path": f"/tracks/{t_idx}/clips/{c_idx}",
                            })
                            operations.append(StructuredEditOperation(
                                target_item_id=clip.get("id"),
                                operation_type=EditOperationType.DELETE,
                                parameters={"reason": "low sharpness"},
                            ))
            if not patches:
                # If no clip was tagged with low sharpness, test deleting the lowest quality clip or provide guidance
                msg = "No clips were detected with sharpness score below threshold (0.4)."
            else:
                msg = f"Removed {len(patches)} blurry / low-sharpness clip(s)."

        # Pattern 4: "delete clip <id>" or "remove clip <id>"
        elif "delete clip" in cmd or "remove clip" in cmd:
            intent_type = "remove_content"
            id_match = re.search(r"(?:delete|remove)\s+clip\s+([a-zA-Z0-9_\-]+)", cmd)
            target_id = id_match.group(1) if id_match else ""
            description = f"Delete clip {target_id}"
            targets.append(target_id)

            for t_idx, track in enumerate(tracks):
                for c_idx, clip in enumerate(track.get("clips", [])):
                    if clip.get("id") == target_id or f"clip-{target_id}" == clip.get("id"):
                        patches.append({
                            "op": "remove",
                            "path": f"/tracks/{t_idx}/clips/{c_idx}",
                        })
                        operations.append(StructuredEditOperation(
                            target_item_id=clip.get("id"),
                            operation_type=EditOperationType.DELETE,
                            parameters={},
                        ))
            msg = f"Deleted clip {target_id}."

        else:
            intent_type = "unknown"
            msg = f"Could not map instruction to a concrete timeline edit: '{command}'"

        # Apply patches
        modified = apply_rfc6902_patch(timeline, patches)
        modified = normalize_timeline(modified)

        return NLPEditResult(
            command=command,
            intent=EditIntent(
                intent_type=intent_type,
                description=description,
                target_elements=targets,
            ),
            operations=operations,
            json_patch=patches,
            modified_timeline=modified,
            message=msg,
        )

    def _build_prompt(self, user_request: str, timeline: Dict[str, Any], memory_context: str = "") -> str:
        simplified_tracks = []
        for t_idx, track in enumerate(timeline.get("tracks", [])):
            clips_summary = [
                {
                    "index": c_idx,
                    "id": c.get("id"),
                    "start": c.get("timeline_start"),
                    "duration": c.get("timeline_duration"),
                    "properties": c.get("properties", {}),
                }
                for c_idx, c in enumerate(track.get("clips", []))
            ]
            simplified_tracks.append({
                "track_index": t_idx,
                "type": track.get("type"),
                "clips": clips_summary,
            })

        system_prompt = f"""You are an AI video editor assistant.
User preferences and history:
{memory_context or 'No recorded user preferences.'}

Now process this editing command:
User Command: {user_request}

Timeline Context: {json.dumps(simplified_tracks)}

Return a valid JSON object matching this schema:
{{
  "intent": {{
    "intent_type": "shorten|speed_up|remove_content|transition|rearrange|filter|style",
    "description": "string",
    "target_elements": ["string"]
  }},
  "operations": [
    {{
      "target_item_id": "string or null",
      "operation_type": "trim|split|delete|move|add",
      "parameters": {{}}
    }}
  ],
  "json_patch": [
    {{
      "op": "add|remove|replace",
      "path": "/tracks/0/clips/0/properties/speed",
      "value": ...
    }}
  ],
  "message": "Human readable summary of changes made"
}}"""
        return system_prompt


_nlp_editor_service: Optional[NLPEditorService] = None


def get_nlp_editor_service() -> NLPEditorService:
    global _nlp_editor_service
    if _nlp_editor_service is None:
        _nlp_editor_service = NLPEditorService()
    return _nlp_editor_service
