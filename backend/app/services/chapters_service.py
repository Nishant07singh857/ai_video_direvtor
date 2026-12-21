"""
ChaptersService — auto-generates YouTube chapters from transcript segments + scene changes.
"""
import logging, re
from typing import List, Dict, Any, Optional
logger = logging.getLogger(__name__)

TITLE_PATTERNS = [
    r'^(intro|introduction|welcome|opening)',
    r'^(conclusion|outro|summary|wrap|end)',
    r'^(part|section|chapter)\s+\d+',
    r'^(how to|what is|why|when|where)',
]

class ChaptersService:
    def generate_chapters_from_transcript(
        self,
        segments: List[Dict[str, Any]],
        min_chapter_duration: float = 30.0,
        max_chapters: int = 20,
    ) -> List[Dict[str, Any]]:
        """
        Generate YouTube chapters from transcript segments.
        Each segment: {start_time, end_time, text}
        Groups segments into chapters based on pauses and topic shifts.
        Returns: [{time: 0, title: 'Introduction'}, ...]
        """
        if not segments:
            # Honest empty result: no transcript, no chapters. Previously a
            # fabricated "Introduction" chapter was returned as if derived.
            return []

        chapters = []
        current_start = 0.0
        current_texts = []
        last_end = 0.0

        for i, seg in enumerate(segments):
            start = float(seg.get('start_time', seg.get('start', 0)))
            end = float(seg.get('end_time', seg.get('end', start + 5)))
            text = str(seg.get('text', '')).strip()

            # Detect chapter break: pause > 2s or every min_chapter_duration
            gap = start - last_end
            elapsed = start - current_start
            is_break = (gap > 2.0 and elapsed >= min_chapter_duration) or elapsed >= 60.0

            if is_break and current_texts:
                title = self._extract_title(' '.join(current_texts))
                chapters.append({
                    'time': round(current_start, 1),
                    'time_str': self._format_time(current_start),
                    'title': title,
                })
                current_start = start
                current_texts = []

            current_texts.append(text)
            last_end = end

        # Last chapter
        if current_texts:
            title = self._extract_title(' '.join(current_texts))
            chapters.append({
                'time': round(current_start, 1),
                'time_str': self._format_time(current_start),
                'title': title,
            })

        # Enforce max chapters
        if len(chapters) > max_chapters:
            step = len(chapters) // max_chapters
            chapters = chapters[::step][:max_chapters]

        # First chapter always at 0:00
        if chapters and chapters[0]['time'] != 0:
            chapters.insert(0, {'time': 0, 'time_str': '0:00', 'title': 'Introduction'})

        return chapters

    def generate_chapters_from_scene_changes(
        self,
        scene_changes: List[Dict[str, Any]],
        min_chapter_duration: float = 30.0,
    ) -> List[Dict[str, Any]]:
        """Generate chapters from scene change timestamps."""
        if not scene_changes:
            return [{'time': 0, 'time_str': '0:00', 'title': 'Part 1'}]

        chapters = [{'time': 0, 'time_str': '0:00', 'title': 'Part 1'}]
        last_time = 0.0
        part = 2

        for sc in scene_changes:
            t = float(sc.get('time', sc.get('pts_time', 0)))
            if t - last_time >= min_chapter_duration:
                chapters.append({
                    'time': round(t, 1),
                    'time_str': self._format_time(t),
                    'title': f'Part {part}',
                })
                last_time = t
                part += 1

        return chapters

    def format_youtube_description(
        self, chapters: List[Dict[str, Any]], prefix: str = ''
    ) -> str:
        """Format chapters as YouTube description block."""
        lines = []
        if prefix:
            lines.append(prefix)
            lines.append('')
        for ch in chapters:
            if not isinstance(ch, dict) or 'time_str' not in ch or 'title' not in ch:
                raise ValueError('each chapter must have time_str and title')
            lines.append(f"{ch['time_str']} {ch['title']}")
        return '\n'.join(lines)

    def _extract_title(self, text: str, max_words: int = 6) -> str:
        text = text.strip()
        # Use first sentence
        sentences = re.split(r'[.!?]+', text)
        first = sentences[0].strip() if sentences else text
        words = first.split()
        return ' '.join(words[:max_words]).title() if words else 'Section'

    def _format_time(self, seconds: float) -> str:
        s = int(seconds)
        h, rem = divmod(s, 3600)
        m, sec = divmod(rem, 60)
        if h > 0:
            return f'{h}:{m:02d}:{sec:02d}'
        return f'{m}:{sec:02d}'

_svc = None
def get_chapters_service() -> ChaptersService:
    global _svc
    if _svc is None:
        _svc = ChaptersService()
    return _svc
