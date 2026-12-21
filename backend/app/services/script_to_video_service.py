"""
ScriptToVideoService — parses a written script/shot list into timeline segments.
Each segment has: scene description, suggested duration, shot type, dialogue/narration.
"""
import logging
import re
import uuid
from typing import List, Dict, Any, Optional

logger = logging.getLogger(__name__)

# Shot type keywords for auto-detection
SHOT_TYPES = {
    'wide': ['wide', 'establishing', 'master', 'landscape'],
    'medium': ['medium', 'mid', 'waist'],
    'close': ['close', 'closeup', 'close-up', 'cu'],
    'extreme_close': ['extreme close', 'ecu', 'macro', 'detail'],
    'aerial': ['aerial', 'drone', 'bird', 'overhead'],
    'pov': ['pov', 'point of view', 'first person'],
    'tracking': ['tracking', 'dolly', 'follow'],
    'pan': ['pan', 'panoramic'],
}

def detect_shot_type(description: str) -> str:
    desc_lower = description.lower()
    for shot_type, keywords in SHOT_TYPES.items():
        for kw in keywords:
            if kw in desc_lower:
                return shot_type
    return 'medium'  # default

def estimate_duration(text: str) -> float:
    """Estimate segment duration based on text length. ~150 words/min narration."""
    words = len(text.split())
    if words < 5:
        return 3.0
    return max(2.0, min(30.0, words / 2.5))


class ScriptToVideoService:
    def parse_script(self, script_text: str) -> List[Dict[str, Any]]:
        """
        Parse a script into structured segments.
        Supports formats:
        - Numbered scenes: '1. Scene description'
        - Scene headers: 'SCENE 1:', 'INT.', 'EXT.'
        - Double newline separated paragraphs
        """
        segments = []
        
        # Try numbered format first
        numbered = re.split(r'(?:^|\n)\s*\d+\.\s+', script_text.strip())
        if len(numbered) > 1:
            parts = numbered[1:]  # skip empty first element
        else:
            # Try SCENE/INT/EXT format
            scene_parts = re.split(r'(?:^|\n)\s*(?:SCENE\s*\d+[:\.]?|INT\.|EXT\.)', script_text.strip(), flags=re.IGNORECASE)
            if len(scene_parts) > 1:
                parts = scene_parts[1:]
            else:
                # Fall back to paragraph splitting
                parts = [p.strip() for p in script_text.strip().split('\n\n') if p.strip()]

        for i, part in enumerate(parts):
            text = part.strip()
            if not text:
                continue
            
            # Extract dialogue (in quotes or parentheses)
            dialogue = []
            # Double quotes / parentheses only: single quotes match
            # contractions ("don't") and produced garbage dialogue.
            for m in re.finditer(r'"(.+?)"|\((.+?)\)', text):
                dialogue.append(m.group(1) or m.group(2))
            
            segments.append({
                'id': str(uuid.uuid4()),
                'index': i,
                'description': text[:200],
                'full_text': text,
                'shot_type': detect_shot_type(text),
                'estimated_duration': estimate_duration(text),
                'dialogue': dialogue,
                'has_narration': bool(dialogue),
            })

        return segments

    def generate_timeline_json(self, segments: List[Dict[str, Any]], fps: float = 30.0) -> Dict[str, Any]:
        """
        Convert parsed segments into a timeline JSON structure.
        """
        tracks = []
        current_time = 0.0
        
        for seg in segments:
            dur = seg['estimated_duration']
            tracks.append({
                'id': seg['id'],
                'type': 'storyboard_slot',
                'start_time': round(current_time, 3),
                'end_time': round(current_time + dur, 3),
                'duration': round(dur, 3),
                'description': seg['description'],
                'shot_type': seg['shot_type'],
                'dialogue': seg.get('dialogue', []),
                'needs_media': True,  # flag for user to assign media
            })
            current_time += dur

        return {
            'total_duration': round(current_time, 3),
            'segment_count': len(segments),
            'fps': fps,
            'tracks': tracks,
        }

    def suggest_broll_for_segments(self, segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Suggest B-roll keywords for each segment based on description."""
        suggestions = []
        for seg in segments:
            words = seg['description'].lower().split()
            # Extract nouns (simple: words > 4 chars, not common)
            common = {'this', 'that', 'with', 'from', 'they', 'have', 'been', 'will', 'then', 'when', 'what', 'there', 'their', 'about'}
            keywords = [w for w in words if len(w) > 4 and w not in common][:5]
            suggestions.append({
                'segment_id': seg['id'],
                'segment_index': seg['index'],
                'suggested_keywords': keywords,
                'shot_type': seg['shot_type'],
            })
        return suggestions


_svc: Optional[ScriptToVideoService] = None

def get_script_to_video_service() -> ScriptToVideoService:
    global _svc
    if _svc is None:
        _svc = ScriptToVideoService()
    return _svc
