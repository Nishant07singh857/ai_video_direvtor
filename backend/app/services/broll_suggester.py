"""
BRollSuggester — analyzes transcript + shot descriptions to suggest B-roll.
Uses keyword extraction + scoring heuristics (no LLM needed).
"""
from __future__ import annotations
import re
import logging
from typing import List, Dict, Any

logger = logging.getLogger(__name__)

# Topic keywords → B-roll category suggestions
TOPIC_BROLL = {
    'nature': ['forest', 'mountains', 'ocean', 'wildlife', 'sunset'],
    'technology': ['laptop', 'code screen', 'smartphone', 'server rack', 'circuit board'],
    'food': ['cooking', 'restaurant', 'ingredients', 'plating', 'market'],
    'travel': ['airport', 'map', 'cityscape', 'landmark', 'passport'],
    'business': ['meeting', 'handshake', 'office', 'whiteboard', 'charts'],
    'fitness': ['gym', 'running', 'weights', 'outdoor exercise', 'yoga'],
    'education': ['classroom', 'books', 'studying', 'whiteboard', 'lecture'],
    'music': ['instruments', 'concert', 'studio', 'headphones', 'vinyl'],
}

KEYWORD_TOPICS = {
    kw: topic
    for topic, kws in {
        'nature': ['forest', 'tree', 'mountain', 'ocean', 'beach', 'wildlife', 'nature', 'outdoor'],
        'technology': ['code', 'software', 'computer', 'ai', 'tech', 'digital', 'app', 'phone'],
        'food': ['food', 'eat', 'cook', 'recipe', 'restaurant', 'meal', 'dish', 'taste'],
        'travel': ['travel', 'trip', 'flight', 'hotel', 'city', 'country', 'explore', 'journey'],
        'business': ['business', 'company', 'work', 'office', 'meeting', 'team', 'project'],
        'fitness': ['gym', 'exercise', 'workout', 'fitness', 'health', 'sport', 'run'],
        'education': ['learn', 'study', 'school', 'university', 'teach', 'course', 'lesson'],
        'music': ['music', 'song', 'band', 'concert', 'album', 'artist', 'sing'],
    }.items()
    for kw in kws
}


class BRollSuggester:
    def suggest_broll_for_transcript(
        self,
        segments: List[Dict[str, Any]],
        max_suggestions: int = 10,
    ) -> List[Dict[str, Any]]:
        """
        Analyze transcript segments and suggest B-roll shots.
        Returns list of: {at_time, duration, topic, search_terms, reason}
        """
        suggestions = []

        for seg in segments:
            start = float(seg.get('start_time', seg.get('start', 0)))
            end = float(seg.get('end_time', seg.get('end', start + 5)))
            text = str(seg.get('text', '')).lower()
            words = re.findall(r'\b\w+\b', text)

            # Find matching topics
            topics_found = {}
            for word in words:
                if word in KEYWORD_TOPICS:
                    topic = KEYWORD_TOPICS[word]
                    topics_found[topic] = topics_found.get(topic, 0) + 1

            for topic, score in sorted(topics_found.items(), key=lambda x: -x[1]):
                terms = TOPIC_BROLL.get(topic, [topic])
                suggestions.append({
                    'at_time': round(start, 2),
                    'duration': round(min(end - start, 5.0), 2),
                    'topic': topic,
                    'search_terms': terms[:3],
                    'reason': f'Keyword match in: "{text[:60]}..."',
                    'score': score,
                })
                break  # One suggestion per segment

        # Sort by score, deduplicate by topic, limit
        seen_topics = set()
        result = []
        for s in sorted(suggestions, key=lambda x: -x['score']):
            if s['topic'] not in seen_topics:
                seen_topics.add(s['topic'])
            result.append(s)
            if len(result) >= max_suggestions:
                break

        return result

    def suggest_search_queries(
        self,
        topics: List[str],
        style: str = 'cinematic',
    ) -> List[str]:
        """Generate stock footage search queries from topics."""
        queries = []
        for topic in topics:
            terms = TOPIC_BROLL.get(topic, [topic])
            for term in terms[:2]:
                queries.append(f'{style} {term} footage')
        return list(dict.fromkeys(queries))  # deduplicate preserving order


_svc = None


def get_broll_suggester() -> BRollSuggester:
    global _svc
    if _svc is None:
        _svc = BRollSuggester()
    return _svc
