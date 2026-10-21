"""
Export Presets Service — maps export presets to FFmpeg command line arguments.
"""
from typing import Dict, List

PRESET_FFMPEG_ARGS: Dict[str, list[str]] = {
    "youtube_1080p": ["-vf", "scale=1920:1080", "-c:v", "libx264", "-crf", "18", "-preset", "slow", "-c:a", "aac", "-b:a", "192k"],
    "youtube_4k":    ["-vf", "scale=3840:2160", "-c:v", "libx264", "-crf", "15", "-preset", "slow", "-c:a", "aac", "-b:a", "320k"],
    "instagram_reels": ["-vf", "scale=1080:1920", "-c:v", "libx264", "-crf", "20", "-preset", "medium", "-c:a", "aac", "-b:a", "128k"],
    "tiktok":        ["-vf", "scale=1080:1920", "-c:v", "libx264", "-crf", "22", "-preset", "medium", "-c:a", "aac", "-b:a", "128k"],
    "twitter":       ["-vf", "scale=1280:720",  "-c:v", "libx264", "-crf", "23", "-preset", "medium", "-c:a", "aac", "-b:a", "128k"],
    "podcast_audio": ["-vn", "-c:a", "libmp3lame", "-b:a", "192k"],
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

