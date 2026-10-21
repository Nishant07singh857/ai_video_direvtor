"""
Idempotent seed data for the built-in render presets.

Phase 32A: Extended presets covering YouTube 1080p/4K, Instagram Reels,
TikTok, Twitter/X, and podcast audio-only.  An in-memory EXPORT_PRESETS dict
is also provided so the rendering service can look up preset parameters by
name without a DB round-trip when building FFmpeg commands.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from sqlalchemy import select

from app.core import database
from app.models import RenderPreset, RenderPresetPlatform


# ---------------------------------------------------------------------------
# In-memory preset definitions used for FFmpeg command building (Phase 32A)
# ---------------------------------------------------------------------------

EXPORT_PRESETS: Dict[str, Dict[str, Any]] = {
    "youtube_1080p": {
        "width": 1920,
        "height": 1080,
        "fps": 30,
        "crf": 18,
        "preset": "medium",
        "video_codec": "libx264",
        "audio_codec": "aac",
        "audio_bitrate": "192k",
        "pixel_format": "yuv420p",
        "container": "mp4",
        "audio_only": False,
    },
    "youtube_4k": {
        "width": 3840,
        "height": 2160,
        "fps": 30,
        "crf": 15,
        "preset": "slow",
        "video_codec": "libx264",
        "audio_codec": "aac",
        "audio_bitrate": "320k",
        "pixel_format": "yuv420p",
        "container": "mp4",
        "audio_only": False,
    },
    "instagram_reels": {
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "crf": 20,
        "preset": "medium",
        "video_codec": "libx264",
        "audio_codec": "aac",
        "audio_bitrate": "128k",
        "pixel_format": "yuv420p",
        "container": "mp4",
        "audio_only": False,
    },
    "tiktok": {
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "crf": 22,
        "preset": "medium",
        "video_codec": "libx264",
        "audio_codec": "aac",
        "audio_bitrate": "128k",
        "pixel_format": "yuv420p",
        "container": "mp4",
        "audio_only": False,
    },
    "twitter": {
        "width": 1280,
        "height": 720,
        "fps": 30,
        "crf": 23,
        "preset": "medium",
        "video_codec": "libx264",
        "audio_codec": "aac",
        "audio_bitrate": "128k",
        "pixel_format": "yuv420p",
        "container": "mp4",
        "audio_only": False,
    },
    "podcast_audio": {
        "width": 0,
        "height": 0,
        "fps": 0,
        "crf": 0,
        "preset": "medium",
        "video_codec": "",
        "audio_codec": "libmp3lame",
        "audio_bitrate": "192k",
        "pixel_format": "",
        "container": "mp3",
        "audio_only": True,
    },
}


def build_ffmpeg_output_options(preset_name: str) -> list[str]:
    """
    Return FFmpeg output option flags for a named export preset.

    This is consumed by the export / render services to construct the
    final FFmpeg command rather than relying solely on DB RenderPreset rows.

    Raises:
        KeyError: if the preset name is not recognised.
    """
    p = EXPORT_PRESETS[preset_name]

    if p.get("audio_only"):
        return [
            "-vn",
            "-acodec", p["audio_codec"],
            "-b:a", p["audio_bitrate"],
        ]

    opts = [
        "-vcodec", p["video_codec"],
        "-crf", str(p["crf"]),
        "-preset", p["preset"],
        "-pix_fmt", p["pixel_format"],
        "-acodec", p["audio_codec"],
        "-b:a", p["audio_bitrate"],
        "-r", str(p["fps"]),
        "-vf", f"scale={p['width']}:{p['height']}",
    ]
    return opts


def build_export_ffmpeg_cmd(
    input_file: str,
    output_file: str,
    preset_name: str,
    watermark_text: str | None = None,
    burn_subtitles_path: str | None = None,
) -> list[str]:
    """
    Build complete FFmpeg command for export with preset + optional watermark/subtitles.
    Returns a list of strings suitable for subprocess.
    """
    PRESETS = {
        "youtube_1080p":  {"vf": "scale=1920:1080", "crf": "18", "preset": "slow",   "acodec": "aac", "ab": "192k"},
        "youtube_4k":     {"vf": "scale=3840:2160", "crf": "15", "preset": "slow",   "acodec": "aac", "ab": "320k"},
        "instagram_reels":{"vf": "scale=1080:1920", "crf": "20", "preset": "medium", "acodec": "aac", "ab": "128k"},
        "tiktok":         {"vf": "scale=1080:1920", "crf": "22", "preset": "medium", "acodec": "aac", "ab": "128k"},
        "twitter":        {"vf": "scale=1280:720",  "crf": "23", "preset": "medium", "acodec": "aac", "ab": "128k"},
        "podcast_audio":  {"audio_only": True, "acodec": "libmp3lame", "ab": "192k"},
    }
    p = PRESETS.get(preset_name, PRESETS["youtube_1080p"])

    cmd = ["ffmpeg", "-y", "-i", input_file]

    if p.get("audio_only"):
        cmd += ["-vn", "-c:a", p["acodec"], "-b:a", p["ab"], output_file]
        return cmd

    # Build video filter chain
    vf_parts = [p["vf"]]
    if burn_subtitles_path:
        vf_parts.append(f"subtitles='{burn_subtitles_path}'")
    if watermark_text:
        safe = watermark_text.replace("'", "")
        vf_parts.append(
            f"drawtext=text='{safe}':fontsize=24:fontcolor=white@0.7:"
            f"x=w-tw-10:y=h-th-10"
        )

    cmd += [
        "-vf", ",".join(vf_parts),
        "-c:v", "libx264", "-crf", p["crf"], "-preset", p["preset"],
        "-c:a", p["acodec"], "-b:a", p["ab"],
        output_file,
    ]
    return cmd


# ---------------------------------------------------------------------------
# DB seed data (existing + extended)
# ---------------------------------------------------------------------------

DEFAULT_PRESETS = (
    dict(name="Preview (Fast)", platform=RenderPresetPlatform.CUSTOM,
         width=640, height=360, fps=30, crf=28, preset="ultrafast", is_default=True,
         audio_bitrate="96k"),
    dict(name="YouTube 1080p", platform=RenderPresetPlatform.YOUTUBE,
         width=1920, height=1080, fps=30, crf=18, preset="medium", is_default=True,
         audio_bitrate="192k"),
    dict(name="YouTube 4K", platform=RenderPresetPlatform.YOUTUBE,
         width=3840, height=2160, fps=30, crf=15, preset="slow", is_default=False,
         audio_bitrate="320k"),
    dict(name="Shorts/Reels 1080x1920", platform=RenderPresetPlatform.SHORTS,
         width=1080, height=1920, fps=30, crf=20, preset="medium", is_default=True,
         audio_bitrate="128k"),
    dict(name="TikTok 1080x1920", platform=RenderPresetPlatform.SHORTS,
         width=1080, height=1920, fps=30, crf=22, preset="medium", is_default=False,
         audio_bitrate="128k"),
    dict(name="Twitter/X 720p", platform=RenderPresetPlatform.GENERIC,
         width=1280, height=720, fps=30, crf=23, preset="medium", is_default=False,
         audio_bitrate="128k"),
    dict(name="Instagram Feed 1080x1080", platform=RenderPresetPlatform.INSTAGRAM,
         width=1080, height=1080, fps=30, crf=23, preset="medium", is_default=True,
         audio_bitrate="128k"),
    dict(name="Generic 1080p", platform=RenderPresetPlatform.GENERIC,
         width=1920, height=1080, fps=30, crf=23, preset="medium", is_default=False,
         audio_bitrate="128k"),
)


async def ensure_default_render_presets() -> int:
    """Insert missing defaults and return the number of rows inserted."""

    inserted = 0
    async with database.async_session_maker() as db:
        existing = await db.execute(select(RenderPreset.name))
        existing_names = set(existing.scalars().all())
        for values in DEFAULT_PRESETS:
            if values["name"] in existing_names:
                continue
            audio_bitrate = values.pop("audio_bitrate", "128k")
            db.add(
                RenderPreset(
                    **values,
                    video_codec="libx264",
                    video_bitrate=None,
                    audio_codec="aac",
                    audio_bitrate=audio_bitrate,
                    pixel_format="yuv420p",
                    container="mp4",
                )
            )
            inserted += 1
            existing_names.add(values["name"])
        await db.commit()
    return inserted
