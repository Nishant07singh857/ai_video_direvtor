"""
Export Presets Service — maps canonical export presets to FFmpeg command line arguments.
Single source of truth derived from `app.services.render_presets.EXPORT_PRESETS`.
"""
from typing import Dict

from app.services.render_presets import EXPORT_PRESETS


def _preset_to_cli_args(p: Dict[str, object]) -> list[str]:
    if p.get("audio_only"):
        return ["-vn", "-c:a", str(p["audio_codec"]), "-b:a", str(p["audio_bitrate"])]
    return [
        "-vf", (f"scale={p['width']}:{p['height']}"
                ":force_original_aspect_ratio=decrease,"
                f"pad={p['width']}:{p['height']}:(ow-iw)/2:(oh-ih)/2,setsar=1"),
        "-c:v", str(p["video_codec"]),
        "-crf", str(p["crf"]),
        "-preset", str(p["preset"]),
        "-c:a", str(p["audio_codec"]),
        "-b:a", str(p["audio_bitrate"]),
        "-ar", "48000",
    ]


PRESET_FFMPEG_ARGS: Dict[str, list[str]] = {
    name: _preset_to_cli_args(spec)
    for name, spec in EXPORT_PRESETS.items()
}


def get_ffmpeg_args_for_preset(preset_name: str) -> list[str]:
    if preset_name in PRESET_FFMPEG_ARGS:
        return list(PRESET_FFMPEG_ARGS[preset_name])

    key = str(preset_name).lower().strip()
    if "4k" in key:
        return list(PRESET_FFMPEG_ARGS["youtube_4k"])
    if "tiktok" in key:
        return list(PRESET_FFMPEG_ARGS["tiktok"])
    if "reel" in key or "short" in key or "instagram" in key:
        return list(PRESET_FFMPEG_ARGS["instagram_reels"])
    if "twitter" in key or "x " in key or "/x" in key:
        return list(PRESET_FFMPEG_ARGS["twitter"])
    if "podcast" in key or "audio" in key:
        return list(PRESET_FFMPEG_ARGS["podcast_audio"])
    if "1080" in key or "youtube" in key:
        return list(PRESET_FFMPEG_ARGS["youtube_1080p"])

    return list(PRESET_FFMPEG_ARGS.get(preset_name, PRESET_FFMPEG_ARGS["youtube_1080p"]))


class ExportPresetsService:
    @staticmethod
    def get_ffmpeg_args(preset_name: str) -> list[str]:
        return get_ffmpeg_args_for_preset(preset_name)

    @staticmethod
    def list_presets() -> list[str]:
        return list(PRESET_FFMPEG_ARGS.keys())

