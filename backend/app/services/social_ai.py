"""Social Media AI engine — platform metadata, captions, hashtags, and optimization."""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

PLATFORM_GUIDELINES: Dict[str, Dict[str, Any]] = {
    "youtube": {
        "max_caption_chars": 5000,
        "hashtag_count": 5,
        "hook_window": "First 15 seconds",
        "tips": [
            "Front-load primary keywords in the first two lines above the fold.",
            "Include timestamp chapters in the description to boost search snippets.",
            "End with a clear subscribe and next-video CTA inside the final 20 seconds.",
            "Pair a high-contrast 1280x720 thumbnail with under 4 words of overlay text.",
        ],
    },
    "instagram": {
        "max_caption_chars": 2200,
        "hashtag_count": 10,
        "hook_window": "First 1.5 seconds",
        "tips": [
            "Open with a bold visual hook in frame 1 before any title card.",
            "Export 9:16 (1080x1920) with captions inside the central safe zone.",
            "Keep Reels between 15 and 45 seconds for higher completion rates.",
            "Ask one specific question in the first caption line to drive comments.",
        ],
    },
    "tiktok": {
        "max_caption_chars": 2200,
        "hashtag_count": 6,
        "hook_window": "First 2 seconds",
        "tips": [
            "Start mid-action or with a direct statement instead of slow fade-ins.",
            "Cut silences tighter than 0.3s to maintain rapid pacing.",
            "Add burned-in high-contrast subtitles above the bottom UI controls.",
            "Export vertical 1080x1920 at 30fps or 60fps.",
        ],
    },
    "twitter": {
        "max_caption_chars": 280,
        "hashtag_count": 3,
        "hook_window": "First 3 seconds",
        "tips": [
            "Lead with a crisp takeaway in under 240 characters so media fits cleanly.",
            "Use burned-in captions since autoplay starts muted in feeds.",
            "Trim clips under 45 seconds for highest replay velocity.",
        ],
    },
    "linkedin": {
        "max_caption_chars": 3000,
        "hashtag_count": 4,
        "hook_window": "First 3 seconds",
        "tips": [
            "Open the post with a clear professional insight or metric.",
            "Format the caption in short 1-2 line paragraphs for mobile scanning.",
            "Keep native 16:9 or 1:1 exports under 90 seconds with burnt-in subtitles.",
        ],
    },
}

DEFAULT_PLATFORM_TAGS: Dict[str, List[str]] = {
    "youtube": ["VideoEditing", "Filmmaking", "ContentCreator", "YouTube"],
    "instagram": ["Reels", "VideoEdit", "BehindTheScenes", "Creator"],
    "tiktok": ["TikTokEdit", "VideoCreator", "StoryTime", "ForYou"],
    "twitter": ["Video", "Storytelling", "Media"],
    "linkedin": ["VideoMarketing", "ContentStrategy", "Production"],
}


def _extract_keywords(description: str, limit: int = 8) -> List[str]:
    stop = {
        "this", "that", "with", "from", "your", "about", "have", "will", "into",
        "very", "more", "make", "some", "them", "they", "what", "when", "where",
        "video", "clip", "footage",
    }
    words = re.findall(r"[A-Za-z][A-Za-z0-9]{2,}", description)
    seen: set[str] = set()
    result: List[str] = []
    for word in words:
        lower = word.lower()
        if lower in stop or lower in seen:
            continue
        seen.add(lower)
        result.append(word.capitalize())
        if len(result) >= limit:
            break
    return result


class SocialAIEngine:
    """Generates social captions, hashtags, and optimization guidance."""

    async def _try_llm(self, prompt: str) -> Dict[str, Any]:
        try:
            from app.core.config import settings
            if not settings.LLM_ENABLED:
                return {}
            from app.services.swarm_orchestrator import BaseVideoAgent
            return await BaseVideoAgent().call_llm(prompt)
        except Exception as exc:
            logger.debug("SocialAIEngine LLM skipped/fallback: %s", exc)
            return {}

    async def generate_caption(self, description: str, platform: str) -> str:
        """Create a platform-tailored caption grounded in the user's description."""
        plat = platform.lower().strip()
        llm = await self._try_llm(
            f"Write a concise engaging {plat} caption for this video: {description}. "
            'Respond in JSON: {"caption": "..."}'
        )
        if isinstance(llm, dict) and llm.get("caption"):
            return str(llm["caption"]).strip()

        clean = " ".join(description.strip().split())
        if plat == "twitter":
            prefix = clean[:210].rstrip()
            return f"{prefix} — Watch till the end." if len(prefix) + 23 <= 280 else clean[:277] + "..."
        if plat == "linkedin":
            return f"{clean}\n\nKey takeaway from this cut — what would you refine next?"
        if plat in {"instagram", "instagram_reels", "tiktok"}:
            return f"{clean}\n\nSave this for later and drop your thoughts below."
        return f"{clean}\n\nChapters & full breakdown below — subscribe for more."

    async def generate_hashtags(self, description: str, platform: str) -> List[str]:
        """Extract topic hashtags + platform tags without duplicating tags."""
        plat = platform.lower().strip().replace("_reels", "").replace("_shorts", "")
        target_count = PLATFORM_GUIDELINES.get(plat, {}).get("hashtag_count", 5)

        llm = await self._try_llm(
            f"Suggest {target_count} relevant hashtags for {plat} based on: {description}. "
            'Respond in JSON: {"hashtags": ["#tag1"]}'
        )
        if isinstance(llm, dict) and isinstance(llm.get("hashtags"), list) and llm["hashtags"]:
            return [str(t) if str(t).startswith("#") else f"#{t}" for t in llm["hashtags"][:target_count]]

        keywords = _extract_keywords(description, limit=target_count)
        tags = [f"#{kw}" for kw in keywords]
        for fallback in DEFAULT_PLATFORM_TAGS.get(plat, DEFAULT_PLATFORM_TAGS["youtube"]):
            candidate = f"#{fallback}"
            if candidate not in tags:
                tags.append(candidate)
        return tags[:target_count]

    async def platform_optimize(self, description: str, platform: str) -> List[str]:
        """Return concrete editing & publishing recommendations for the chosen platform."""
        plat = platform.lower().strip().replace("_reels", "").replace("_shorts", "")
        llm = await self._try_llm(
            f"Give 4 concise {plat} optimization tips for a video about: {description}. "
            'Respond in JSON: {"tips": ["..."]}'
        )
        if isinstance(llm, dict) and isinstance(llm.get("tips"), list) and llm["tips"]:
            return [str(t) for t in llm["tips"][:6]]

        guide = PLATFORM_GUIDELINES.get(plat, PLATFORM_GUIDELINES["youtube"])
        tips = list(guide["tips"])
        if len(description.split()) > 30 and plat in {"twitter", "tiktok"}:
            tips.insert(0, f"Tighten messaging for {plat}: highlight a single core hook in the {guide['hook_window'].lower()}.")
        return tips

    async def generate_auto_shorts(
        self,
        timeline_json: Dict[str, Any],
        *,
        platform: str = "youtube_shorts",
        max_clips: int = 3,
        max_seconds: int = 45,
        title_hint: str = "Highlight",
    ) -> List[Dict[str, Any]]:
        """Slice a long-form canonical timeline into standalone short-form windows."""
        from app.core.timeline import normalize_timeline

        canonical = normalize_timeline(timeline_json)
        video_clips = [
            clip
            for track in canonical.get("tracks", [])
            if str(track.get("type", "")).lower() == "video"
            for clip in track.get("clips", [])
        ]
        total = float(canonical.get("total_duration", 0.0) or 0.0)
        if total <= 0 and not video_clips:
            return []

        cap = max(5.0, float(max_seconds))
        shorts: List[Dict[str, Any]] = []

        if video_clips:
            bucket_start = float(video_clips[0].get("timeline_start", 0.0))
            bucket_end = float(video_clips[0].get("timeline_end", 0.0))
            bucket_clips = [video_clips[0].get("id")]

            for clip in video_clips[1:]:
                c_end = float(clip.get("timeline_end", 0.0))
                if (c_end - bucket_start) <= cap:
                    bucket_end = max(bucket_end, c_end)
                    bucket_clips.append(clip.get("id"))
                else:
                    shorts.append(
                        {
                            "short_index": len(shorts) + 1,
                            "platform": platform,
                            "start_time": round(bucket_start, 3),
                            "end_time": round(bucket_end, 3),
                            "duration": round(max(0.1, bucket_end - bucket_start), 3),
                            "clip_ids": bucket_clips,
                        }
                    )
                    if len(shorts) >= max_clips:
                        break
                    bucket_start = float(clip.get("timeline_start", 0.0))
                    bucket_end = c_end
                    bucket_clips = [clip.get("id")]

            if len(shorts) < max_clips and bucket_clips:
                shorts.append(
                    {
                        "short_index": len(shorts) + 1,
                        "platform": platform,
                        "start_time": round(bucket_start, 3),
                        "end_time": round(min(bucket_end, bucket_start + cap), 3),
                        "duration": round(min(cap, max(0.1, bucket_end - bucket_start)), 3),
                        "clip_ids": bucket_clips,
                    }
                )
        else:
            cursor = 0.0
            while cursor < total and len(shorts) < max_clips:
                end = min(total, cursor + cap)
                shorts.append(
                    {
                        "short_index": len(shorts) + 1,
                        "platform": platform,
                        "start_time": round(cursor, 3),
                        "end_time": round(end, 3),
                        "duration": round(end - cursor, 3),
                        "clip_ids": [],
                    }
                )
                cursor = end

        for item in shorts:
            item["title"] = f"{title_hint} — Part {item['short_index']}"
            item["aspect_ratio"] = "9:16" if platform in {"youtube_shorts", "instagram_reels", "tiktok"} else "16:9"
            item["hashtags"] = await self.generate_hashtags(item["title"], platform)
        return shorts


_social_engine: SocialAIEngine | None = None


def get_social_ai_engine() -> SocialAIEngine:
    global _social_engine
    if _social_engine is None:
        _social_engine = SocialAIEngine()
    return _social_engine
