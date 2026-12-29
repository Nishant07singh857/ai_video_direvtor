"""
Idempotent seed data for the built-in render presets.

EXPORT_PRESETS and the DB seed defaults are DERIVED from the canonical
table in video_engine.rendering.export.CANONICAL_EXPORT_PRESETS (single
source of truth, Gap 1) so the rendering service can look up preset
parameters by key without a DB round-trip.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from sqlalchemy import select

from app.core import database
from app.models import RenderPreset, RenderPresetPlatform


# ---------------------------------------------------------------------------
# In-memory preset definitions used for FFmpeg command building (Phase 32A)
# ---------------------------------------------------------------------------

from video_engine.rendering.export import CANONICAL_EXPORT_PRESETS

# Derived from the canonical table in video_engine.rendering.export —
# the single source of truth. Keys are the canonical preset keys.
EXPORT_PRESETS: Dict[str, Dict[str, Any]] = {
    preset.key: {
        "name": preset.name,
        "width": preset.width,
        "height": preset.height,
        "fps": preset.fps,
        "crf": preset.crf,
        "preset": preset.preset,
        "video_codec": preset.video_codec,
        "audio_codec": preset.audio_codec,
        "audio_bitrate": preset.audio_bitrate,
        "pixel_format": preset.pixel_format,
        "container": preset.container,
        "audio_only": preset.audio_only,
    }
    for preset in CANONICAL_EXPORT_PRESETS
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
        # Aspect-preserving fit + pad: a plain scale=W:H stretched a
        # vertical video into the youtube preset (audit P2-9).
        "-vf", (f"scale={p['width']}:{p['height']}"
                ":force_original_aspect_ratio=decrease,"
                f"pad={p['width']}:{p['height']}:(ow-iw)/2:(oh-ih)/2,setsar=1"),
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
    Single source of truth driven by EXPORT_PRESETS.
    """
    from app.core.config import settings
    from video_engine.rendering.timeline_to_ffmpeg import TimelineCompiler

    p = EXPORT_PRESETS.get(preset_name, EXPORT_PRESETS["youtube_1080p"])
    ffmpeg_bin = settings.FFMPEG_PATH or "ffmpeg"
    cmd = [ffmpeg_bin, "-y", "-i", input_file]

    if p.get("audio_only"):
        cmd += ["-vn", "-c:a", p["audio_codec"], "-b:a", p["audio_bitrate"], output_file]
        return cmd

    vf_parts = [
        f"scale={p['width']}:{p['height']}"
        ":force_original_aspect_ratio=decrease",
        f"pad={p['width']}:{p['height']}:(ow-iw)/2:(oh-ih)/2",
        "setsar=1",
    ]
    if burn_subtitles_path:
        sub_escaped = TimelineCompiler._escape_filter_path(burn_subtitles_path)
        vf_parts.append(f"subtitles='{sub_escaped}'")
    if watermark_text:
        safe = TimelineCompiler._escape_drawtext(watermark_text)
        vf_parts.append(
            # expansion=none: "50% OFF" watermark used to die with
            # "Stray % near ' OFF'" (audit P2-9).
            f"drawtext=text='{safe}':expansion=none:fontsize=24:"
            f"fontcolor=white@0.7:x=w-tw-10:y=h-th-10"
        )

    cmd += [
        "-vf", ",".join(vf_parts),
        "-c:v", p["video_codec"], "-crf", str(p["crf"]), "-preset", str(p["preset"]),
        "-c:a", p["audio_codec"], "-b:a", p["audio_bitrate"], "-ar", "48000",
        output_file,
    ]
    return cmd


# ---------------------------------------------------------------------------
# DB seed data (existing + extended)
# ---------------------------------------------------------------------------

DEFAULT_PRESETS = tuple(
    dict(
        name=preset.name,
        platform=RenderPresetPlatform(preset.db_platform or preset.platform.value),
        width=preset.width,
        height=preset.height,
        fps=preset.fps,
        crf=preset.crf,
        preset=preset.preset,
        is_default=preset.is_default,
        audio_bitrate=preset.audio_bitrate,
    )
    for preset in CANONICAL_EXPORT_PRESETS
    if preset.db_default
)


async def ensure_default_render_presets() -> int:
    """Insert missing defaults and return the number of rows inserted."""

    inserted = 0
    async with database.async_session_maker() as db:
        existing = await db.execute(select(RenderPreset.name))
        existing_names = set(existing.scalars().all())
        for raw_values in DEFAULT_PRESETS:
            values = dict(raw_values)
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
