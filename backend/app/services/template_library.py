"""
Template Library — built-in project templates for common video types.
Each template is a dict describing tracks, default clips, settings.
"""
from typing import Dict, List, Any, Optional
import copy

BUILTIN_TEMPLATES: Dict[str, Dict[str, Any]] = {
    'youtube_vlog': {
        'name': 'YouTube Vlog',
        'description': 'Standard vlog format with intro, main content, outro',
        'category': 'youtube',
        'duration_hint': 600,
        'aspect_ratio': '16:9',
        'resolution': [1920, 1080],
        'fps': 30,
        'tracks': [
            {'id': 'v1', 'type': 'video', 'name': 'Main Camera', 'clips': []},
            {'id': 'v2', 'type': 'video', 'name': 'B-Roll', 'clips': []},
            {'id': 'a1', 'type': 'audio', 'name': 'Dialogue', 'volume': 1.0, 'clips': []},
            {'id': 'a2', 'type': 'audio', 'name': 'Background Music', 'volume': 0.15, 'clips': []},
        ],
        'color_preset': 'cinematic_warm',
        'export_preset': 'youtube_1080p',
    },
    'podcast_video': {
        'name': 'Podcast Video',
        'description': 'Two-person interview or solo podcast setup',
        'category': 'podcast',
        'duration_hint': 3600,
        'aspect_ratio': '16:9',
        'resolution': [1920, 1080],
        'fps': 30,
        'tracks': [
            {'id': 'v1', 'type': 'video', 'name': 'Speaker A', 'clips': []},
            {'id': 'v2', 'type': 'video', 'name': 'Speaker B', 'clips': []},
            {'id': 'a1', 'type': 'audio', 'name': 'Speaker A Audio', 'volume': 1.0, 'clips': []},
            {'id': 'a2', 'type': 'audio', 'name': 'Speaker B Audio', 'volume': 1.0, 'clips': []},
        ],
        'color_preset': 'documentary',
        'export_preset': 'youtube_1080p',
    },
    'instagram_reel': {
        'name': 'Instagram Reel',
        'description': 'Short-form vertical video for Instagram Reels',
        'category': 'social',
        'duration_hint': 60,
        'aspect_ratio': '9:16',
        'resolution': [1080, 1920],
        'fps': 30,
        'tracks': [
            {'id': 'v1', 'type': 'video', 'name': 'Main Video', 'clips': []},
            {'id': 'a1', 'type': 'audio', 'name': 'Music', 'volume': 0.8, 'clips': []},
        ],
        'color_preset': 'vibrant',
        'export_preset': 'instagram_reels',
    },
    'corporate_presentation': {
        'name': 'Corporate Presentation',
        'description': 'Professional explainer or presentation video',
        'category': 'corporate',
        'duration_hint': 300,
        'aspect_ratio': '16:9',
        'resolution': [1920, 1080],
        'fps': 30,
        'tracks': [
            {'id': 'v1', 'type': 'video', 'name': 'Screen Recording', 'clips': []},
            {'id': 'v2', 'type': 'video', 'name': 'Presenter Cam', 'clips': []},
            {'id': 'a1', 'type': 'audio', 'name': 'Narration', 'volume': 1.0, 'clips': []},
        ],
        'color_preset': 'documentary',
        'export_preset': 'youtube_1080p',
    },
    'short_film': {
        'name': 'Short Film',
        'description': 'Cinematic short film with multiple angles',
        'category': 'film',
        'duration_hint': 600,
        'aspect_ratio': '2.39:1',
        'resolution': [1920, 804],
        'fps': 24,
        'tracks': [
            {'id': 'v1', 'type': 'video', 'name': 'Main', 'clips': []},
            {'id': 'v2', 'type': 'video', 'name': 'Insert Shots', 'clips': []},
            {'id': 'a1', 'type': 'audio', 'name': 'Dialogue', 'volume': 1.0, 'clips': []},
            {'id': 'a2', 'type': 'audio', 'name': 'Score', 'volume': 0.4, 'clips': []},
            {'id': 'a3', 'type': 'audio', 'name': 'SFX', 'volume': 0.7, 'clips': []},
        ],
        'color_preset': 'bleach_bypass',
        'export_preset': 'youtube_4k',
    },
    'music_video': {
        'name': 'Music Video',
        'description': 'Fast-paced music video with cuts to beat',
        'category': 'music',
        'duration_hint': 240,
        'aspect_ratio': '16:9',
        'resolution': [1920, 1080],
        'fps': 30,
        'tracks': [
            {'id': 'v1', 'type': 'video', 'name': 'Performance', 'clips': []},
            {'id': 'v2', 'type': 'video', 'name': 'Narrative', 'clips': []},
            {'id': 'a1', 'type': 'audio', 'name': 'Music Track', 'volume': 1.0, 'clips': []},
        ],
        'color_preset': 'vibrant',
        'export_preset': 'youtube_1080p',
    },
}

def list_templates() -> List[Dict[str, Any]]:
    return [
        {
            'id': key,
            'name': t['name'],
            'description': t['description'],
            'category': t['category'],
            'duration_hint': t['duration_hint'],
            'aspect_ratio': t['aspect_ratio'],
        }
        for key, t in BUILTIN_TEMPLATES.items()
    ]

def get_template(template_id: str) -> Optional[Dict[str, Any]]:
    tmpl = BUILTIN_TEMPLATES.get(template_id)
    if tmpl is None:
        return None
    return copy.deepcopy(tmpl)

def apply_template_to_timeline(template_id: str, project_name: str = '') -> Dict[str, Any]:
    """Create a new timeline_json dict from a template."""
    tmpl = get_template(template_id)
    if not tmpl:
        raise ValueError(f'Template {template_id!r} not found')
    return {
        'template_id': template_id,
        'project_name': project_name,
        'resolution': tmpl['resolution'],
        'fps': tmpl['fps'],
        'aspect_ratio': tmpl['aspect_ratio'],
        'tracks': tmpl['tracks'],
        'total_duration': 0,
        'color_preset': tmpl.get('color_preset', 'documentary'),
        'export_preset': tmpl.get('export_preset', 'youtube_1080p'),
    }
