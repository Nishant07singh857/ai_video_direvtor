"""Screenplay Service (Phase 18): Fountain parser, scene sluglines, and shotlist generation."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple


_SLUG_RE = re.compile(
    r"^(INT\.?/EXT\.?|EXT\.?/INT\.?|INT\.?|EXT\.?|I/E\.?)\s+(.+?)(?:\s*-\s*([A-Z0-9 /]+))?$",
    re.IGNORECASE,
)


def parse_slugline(heading: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Split a screenplay heading into (setting, location, time_of_day)."""
    clean = (heading or "").strip()
    if not clean:
        return None, None, None
    match = _SLUG_RE.match(clean)
    if match:
        setting = match.group(1).upper().rstrip(".") + "."
        location = match.group(2).strip()
        tod = match.group(3).strip().upper() if match.group(3) else None
        return setting, location, tod
    return None, clean, None


def format_heading(
    setting: Optional[str],
    location: Optional[str],
    time_of_day: Optional[str],
    scene_number: str = "",
) -> str:
    parts = [p for p in (setting, location) if p]
    head = " ".join(parts)
    if time_of_day:
        head = f"{head} - {time_of_day}" if head else time_of_day
    return head or f"Scene {scene_number}".strip()


class ScreenplayService:
    """Fountain-compatible script parser and shot-list planner."""

    def get_info(self) -> Dict[str, str]:
        return {"status": "ok", "module": "screenplay"}

    def parse_script(self, script_text: str, default_title: str = "Untitled Script") -> Dict[str, Any]:
        lines = (script_text or "").splitlines()
        title = default_title
        author: Optional[str] = None
        scenes: List[Dict[str, Any]] = []
        characters_seen: set[str] = set()

        current_scene: Optional[Dict[str, Any]] = None
        current_char: Optional[str] = None
        current_paren: Optional[str] = None
        scene_counter = 0

        for raw in lines:
            stripped = raw.strip()
            if not stripped:
                current_char = None
                current_paren = None
                continue

            if stripped.lower().startswith("title:") and scene_counter == 0:
                title = stripped.split(":", 1)[1].strip() or title
                continue
            if stripped.lower().startswith("author:") and scene_counter == 0:
                author = stripped.split(":", 1)[1].strip() or author
                continue

            slug_match = _SLUG_RE.match(stripped)
            if slug_match:
                scene_counter += 1
                setting, location, tod = parse_slugline(stripped)
                current_scene = {
                    "scene_number": str(scene_counter),
                    "setting": setting,
                    "location": location,
                    "time_of_day": tod,
                    "heading": stripped,
                    "action_lines": [],
                    "dialogue": [],
                }
                scenes.append(current_scene)
                current_char = None
                current_paren = None
                continue

            if current_scene is None:
                scene_counter += 1
                current_scene = {
                    "scene_number": str(scene_counter),
                    "setting": "INT.",
                    "location": "STUDIO",
                    "time_of_day": "DAY",
                    "heading": "INT. STUDIO - DAY",
                    "action_lines": [],
                    "dialogue": [],
                }
                scenes.append(current_scene)

            if stripped.startswith("(") and stripped.endswith(")") and current_char:
                current_paren = stripped.strip("() ")
                continue

            # Character cue: ALL CAPS line (not ending with period/exclamation or too long)
            if (
                current_char is None
                and len(stripped) <= 35
                and stripped == stripped.upper()
                and any(c.isalpha() for c in stripped)
                and not stripped.endswith((".", "!", "?"))
                and not stripped.startswith(("FADE", "CUT TO", "DISSOLVE"))
            ):
                char_name = re.sub(r"\s*\(.*?\)\s*$", "", stripped).strip()
                if char_name:
                    current_char = char_name
                    characters_seen.add(char_name)
                continue

            if current_char:
                current_scene["dialogue"].append(
                    {
                        "character": current_char,
                        "text": stripped,
                        "parenthetical": current_paren,
                        "order_index": len(current_scene["dialogue"]) + 1,
                    }
                )
                current_paren = None
            else:
                current_scene["action_lines"].append(stripped)

        return {
            "title": title,
            "author": author,
            "characters": sorted(characters_seen),
            "scenes": scenes,
        }

    def deterministic_shotlist(self, scenes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        shots: List[Dict[str, Any]] = []
        for scene in scenes:
            sc_num = scene.get("scene_number")
            heading = scene.get("heading") or "Scene"
            shots.append(
                {
                    "scene_number": sc_num,
                    "shot_type": "wide",
                    "description": f"Establishing shot: {heading}",
                    "duration_seconds": 4,
                }
            )
            dialogue = scene.get("dialogue") or []
            for d in dialogue:
                shots.append(
                    {
                        "scene_number": sc_num,
                        "shot_type": "medium",
                        "description": f"{d.get('character', 'Actor')}: {str(d.get('text', ''))[:80]}",
                        "duration_seconds": max(3, min(10, int(len(str(d.get("text", "")).split()) * 0.6) or 3)),
                    }
                )
        return shots

    async def generate_shotlist(self, scenes: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        from app.core.config import settings
        if settings.LLM_ENABLED and settings.LLM_API_URL:
            try:
                from app.services.swarm_orchestrator import BaseVideoAgent
                scene_text = "\n".join(
                    f"Scene {s.get('scene_number')}: {s.get('heading')}" for s in scenes
                )
                prompt = (
                    "Break these screenplay scenes into a concise JSON shotlist "
                    '{"shots":[{"scene_number":"1","shot_type":"wide","description":"...","duration_seconds":4}]}.\n'
                    f"{scene_text}"
                )
                resp = await BaseVideoAgent().call_llm(prompt)
                if isinstance(resp, dict) and isinstance(resp.get("shots"), list):
                    return resp["shots"], None
                if isinstance(resp, str):
                    parsed = json.loads(resp)
                    if isinstance(parsed.get("shots"), list):
                        return parsed["shots"], None
            except Exception as exc:
                return self.deterministic_shotlist(scenes), f"LLM fallback: {exc}"
        return self.deterministic_shotlist(scenes), None
