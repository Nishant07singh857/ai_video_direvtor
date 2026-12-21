"""
Preview rendering settings and utilities.
Fast, low-resolution rendering for quick feedback.
"""

import re
from typing import Dict, Any, Mapping, Optional, Tuple
from dataclasses import dataclass


@dataclass
class PreviewSettings:
    """Settings for preview rendering."""
    width: int = 640
    height: int = 360
    fps: int = 30
    video_codec: str = "libx264"
    video_bitrate: str = None  # Use CRF instead
    crf: int = 28
    preset: str = "ultrafast"
    audio_codec: str = "aac"
    audio_bitrate: str = "128k"
    pixel_format: str = "yuv420p"
    audio_sample_rate: int = 48000
    container: str = "mp4"

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for FFmpeg."""
        return {
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "video_codec": self.video_codec,
            "video_bitrate": self.video_bitrate,
            "crf": self.crf,
            "preset": self.preset,
            "audio_codec": self.audio_codec,
            "audio_bitrate": self.audio_bitrate,
            "pixel_format": self.pixel_format,
            "audio_sample_rate": self.audio_sample_rate,
            "container": self.container,
        }


# Default preview settings
DEFAULT_PREVIEW_SETTINGS = PreviewSettings()

# Preview long edge. Landscape 1920x1080 -> 640x360 (the historical
# default), vertical 1080x1920 -> 360x640, square -> 640x640.
PREVIEW_LONG_EDGE = 640


def _positive_pair(width: Any, height: Any) -> Optional[Tuple[float, float]]:
    try:
        w, h = float(width), float(height)
    except (TypeError, ValueError):
        return None
    if w > 0 and h > 0:
        return w, h
    return None


def _timeline_source_dimensions(
    timeline_json: Optional[Mapping[str, Any]],
) -> Optional[Tuple[float, float]]:
    """Extract declared timeline dimensions/aspect, in canonical-first order.

    Timeline creation stores ``resolution_width``/``resolution_height``;
    other writers use ``output_settings``, ``resolution`` (dict, [w, h] or
    "WxH") or a bare ``aspect_ratio`` ("9:16"). Returns None when the
    timeline declares none of them.
    """
    if not isinstance(timeline_json, Mapping):
        return None

    pair = _positive_pair(
        timeline_json.get("resolution_width"), timeline_json.get("resolution_height")
    )
    if pair:
        return pair

    output_settings = timeline_json.get("output_settings")
    if isinstance(output_settings, Mapping):
        pair = _positive_pair(output_settings.get("width"), output_settings.get("height"))
        if pair:
            return pair

    resolution = timeline_json.get("resolution")
    if isinstance(resolution, Mapping):
        pair = _positive_pair(resolution.get("width"), resolution.get("height"))
        if pair:
            return pair
    elif isinstance(resolution, (list, tuple)) and len(resolution) >= 2:
        pair = _positive_pair(resolution[0], resolution[1])
        if pair:
            return pair
    elif isinstance(resolution, str):
        match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*[x:]\s*(\d+(?:\.\d+)?)\s*", resolution)
        if match:
            pair = _positive_pair(match.group(1), match.group(2))
            if pair:
                return pair

    pair = _positive_pair(timeline_json.get("width"), timeline_json.get("height"))
    if pair:
        return pair

    aspect = timeline_json.get("aspect_ratio")
    if isinstance(aspect, str):
        match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*[:/x]\s*(\d+(?:\.\d+)?)\s*", aspect)
        if match:
            return _positive_pair(match.group(1), match.group(2))
    return None


def _even(value: float) -> int:
    """Round to the nearest even integer >= 2 (yuv420p requires even dims)."""
    return max(2, int(round(value / 2.0)) * 2)


def timeline_preview_dimensions(
    timeline_json: Optional[Mapping[str, Any]],
    long_edge: int = PREVIEW_LONG_EDGE,
) -> Optional[Tuple[int, int]]:
    """Preview (width, height) preserving the timeline aspect, or None.

    Scales the declared timeline size so its long edge is ``long_edge``;
    preview size is fixed regardless of source resolution.
    """
    source = _timeline_source_dimensions(timeline_json)
    if source is None:
        return None
    src_w, src_h = source
    scale = long_edge / max(src_w, src_h)
    return _even(src_w * scale), _even(src_h * scale)


def get_preview_settings(
    timeline_json: Optional[Mapping[str, Any]] = None,
) -> PreviewSettings:
    """Get preview settings, respecting the timeline aspect when given.

    Without timeline dimensions this is the historical 640x360 landscape
    default; a vertical (1080x1920) timeline yields 360x640 instead of a
    letterboxed landscape frame.
    """
    dimensions = timeline_preview_dimensions(timeline_json)
    if dimensions is None:
        return PreviewSettings()
    width, height = dimensions
    return PreviewSettings(width=width, height=height)


def create_preview_settings(
    width: int = 640,
    height: int = 360,
    fps: int = 30,
    crf: int = 28,
) -> PreviewSettings:
    """Create custom preview settings."""
    return PreviewSettings(
        width=width,
        height=height,
        fps=fps,
        crf=crf,
    )
