"""
Timeline to FFmpeg compiler.
Converts Phase 4 timeline JSON into FFmpeg filter_complex and arguments.
"""

import os
import math
import textwrap
import platform
from typing import Any, Dict, List, Optional, Tuple
from dataclasses import dataclass, field

from video_engine.rendering.nested_zoom import (
    nested_zoom_filter, validate_nested_zoom)


# Phase 15: Recognized image file extensions for still-image timeline inputs
IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".bmp", ".tiff", ".tif", ".webp"})


@dataclass
class ResolvedClip:
    """A clip with resolved source file path."""
    clip_id: str
    track_type: str  # 'video' or 'audio'
    source_path: str
    source_start: float
    source_end: float
    source_duration: float
    timeline_start: float
    timeline_end: float
    timeline_duration: float
    sequence_order: int
    properties: Dict[str, Any] = field(default_factory=dict)
    track_index: int = 0  # Layer, independent of sequence_order within a track.


@dataclass
class FFmpegInputs:
    """FFmpeg input file specifications."""
    inputs: List[str]  # input file paths
    input_options: List[List[str]]  # per-input options
    filter_complex: str
    output_mapping: List[str]  # -map arguments
    output_options: List[str]


@dataclass
class CompileResult:
    """Result of timeline compilation."""
    ffmpeg_inputs: FFmpegInputs
    total_duration: float
    video_track_count: int
    audio_track_count: int
    warnings: List[str] = field(default_factory=list)



def wrap_text_for_frame(text: str, frame_width: int, font_size: float,
                        max_lines: int = 3) -> tuple[list[str], int]:
    """Wrap overlay text so it never runs off-frame; shrink font if needed.

    Approx glyph width 0.58*fontsize (Arial bold-ish).  Returns
    (lines, fitted_font_size).  Long single words shrink the font
    instead of being cut.
    """
    clean = " ".join(str(text or "").split())
    if not clean:
        return [], int(font_size)
    size = max(18, int(font_size))
    while size > 18:
        max_chars = max(6, int((frame_width * 0.92) / (0.58 * size)))
        lines = textwrap.wrap(clean, width=max_chars) or [clean]
        if len(lines) <= max_lines and all(len(line) <= max_chars for line in lines):
            return lines, size
        size = int(size * 0.88)
    max_chars = max(6, int((frame_width * 0.92) / (0.58 * size)))
    return (textwrap.wrap(clean, width=max_chars) or [clean])[:max_lines], size


TRANSITION_MAP: Dict[str, str] = {
    'fade': 'fade',
    'dissolve': 'dissolve',
    'wipe_left': 'wipeleft',
    'wipe_right': 'wiperight',
    'slide_left': 'slideleft',
    'slide_right': 'slideright',
    'wipeleft': 'wipeleft',
    'wiperight': 'wiperight',
    'slideleft': 'slideleft',
    'slideright': 'slideright',
    # 3D-style transitions (xfade approximations, honestly labelled):
    # cube flip squeezes horizontally like a rotating cube face,
    # page turn winds across, perspective zoom zooms through.
    'cube_flip': 'squeezeh',
    'cubeflip': 'squeezeh',
    'page_turn': 'hlwind',
    'pageturn': 'hlwind',
    'perspective_zoom': 'zoomin',
    'zoom_in': 'zoomin',
    'zoomin': 'zoomin',
    'circle_open': 'circleopen',
    # Hard cut: xfade chain needs a transition per pair, so a hard cut
    # is a 1-frame fade (duration set by producer, ~0.033s at 30fps).
    'hard_cut': 'fade',
    'cut': 'fade',
    'radial': 'radial',
}


def apply_xfade_transitions(clips: list, transitions: list, durations: list = None) -> str:
    """
    Build chained FFmpeg xfade filter string segment between adjacent clips.

    Args:
        clips: List of ResolvedClip objects, dicts, or stream label strings (e.g. ['[0:v]', '[1:v]']).
        transitions: List of transitions between adjacent clip pairs (dicts, ClipTransition, or strings).

    Returns:
        Filter complex segment string, e.g.:
        [0:v][1:v]xfade=transition=fade:duration=0.5:offset=4.5[v01];[v01][2:v]xfade=transition=dissolve:duration=0.5:offset=9[v02]
    """
    if not clips or len(clips) < 2 or not transitions:
        return ""

    transition_map = TRANSITION_MAP

    def _get_label(c, idx: int) -> str:
        if isinstance(c, str):
            c_str = c.strip()
            return c_str if (c_str.startswith("[") and c_str.endswith("]")) else f"[{c_str}]"
        if isinstance(c, dict):
            lbl = c.get("label") or c.get("stream_label")
            if lbl:
                lbl_str = str(lbl).strip()
                return lbl_str if (lbl_str.startswith("[") and lbl_str.endswith("]")) else f"[{lbl_str}]"
            return f"[v{idx}_prep]"
        if hasattr(c, "label") and c.label:
            lbl_str = str(c.label).strip()
            return lbl_str if (lbl_str.startswith("[") and lbl_str.endswith("]")) else f"[{lbl_str}]"
        return f"[v{idx}_prep]"

    def _get_duration(c) -> float:
        if isinstance(c, (int, float)):
            return float(c)
        if hasattr(c, "timeline_duration") and c.timeline_duration is not None:
            return float(c.timeline_duration)
        if hasattr(c, "source_duration") and c.source_duration is not None:
            return float(c.source_duration)
        if isinstance(c, dict):
            val = c.get("duration") or c.get("timeline_duration") or c.get("source_duration")
            if val is not None:
                return float(val)
        return 5.0

    labels = [_get_label(c, i) for i, c in enumerate(clips)]
    if durations is None:
        durations = [_get_duration(c) for c in clips]

    filter_segments: List[str] = []
    current_stream = labels[0]
    cumulative_duration = durations[0]

    num_pairs = min(len(clips) - 1, len(transitions))
    for i in range(num_pairs):
        t = transitions[i]
        if t is None:
            continue

        if isinstance(t, str):
            t_type = t
            t_dur = 0.5
        elif isinstance(t, dict):
            t_type = t.get("transition_type") or t.get("type", "fade")
            t_dur = t.get("duration_seconds") if t.get("duration_seconds") is not None else t.get("duration", 0.5)
        elif hasattr(t, "transition_type"):
            t_type = t.transition_type
            t_dur = getattr(t, "duration_seconds", getattr(t, "duration", 0.5))
        elif hasattr(t, "type"):
            t_type = t.type
            t_dur = getattr(t, "duration_seconds", getattr(t, "duration", 0.5))
        else:
            t_type = "fade"
            t_dur = 0.5

        if str(t_type).lower() == "none":
            continue

        trans_name = transition_map.get(str(t_type).lower(), "fade")
        trans_dur = float(t_dur) if t_dur is not None else 0.5

        offset = max(0.0, cumulative_duration - trans_dur)
        offset_val = f"{offset:g}"
        dur_val = f"{trans_dur:g}"

        next_stream = labels[i + 1]
        out_label = f"v0{i+1}"

        segment = f"{current_stream}{next_stream}xfade=transition={trans_name}:duration={dur_val}:offset={offset_val}[{out_label}]"
        filter_segments.append(segment)

        current_stream = f"[{out_label}]"
        cumulative_duration = offset + durations[i + 1]

    return ";".join(filter_segments)


def build_chromakey_filter(clip: Any = None, chroma_settings: Any = None) -> str:
    """
    Build an FFmpeg colorkey / chromakey filter string for green/blue screen removal.

    Args:
        clip: The ResolvedClip or clip dict (optional context).
        chroma_settings: Dict or ChromaKeySettings with keys: color, similarity, blend.

    Returns:
        FFmpeg filter string, e.g.:
        colorkey=color=0x00FF00:similarity=0.3:blend=0.1
    """
    if hasattr(chroma_settings, "model_dump"):
        settings = chroma_settings.model_dump()
    elif hasattr(chroma_settings, "dict"):
        settings = chroma_settings.dict()
    elif isinstance(chroma_settings, dict):
        settings = chroma_settings
    elif isinstance(chroma_settings, str):
        settings = {"color": chroma_settings}
    else:
        settings = {}

    color = settings.get("color", "0x00FF00")
    if isinstance(color, str):
        color = color.strip()
        if color.startswith("#"):
            color = "0x" + color[1:].upper()
    elif not color:
        color = "0x00FF00"

    similarity = settings.get("similarity", 0.3)
    blend = settings.get("blend", 0.1)

    try:
        sim_val = f"{float(similarity):g}"
    except (ValueError, TypeError):
        sim_val = "0.3"

    try:
        blend_val = f"{float(blend):g}"
    except (ValueError, TypeError):
        blend_val = "0.1"

    filter_name = settings.get("filter", "colorkey")
    if filter_name == "chromakey":
        return f"chromakey=color={color}:similarity={sim_val}:blend={blend_val}"
    return f"colorkey=color={color}:similarity={sim_val}:blend={blend_val}"


def build_multitrack_overlay(tracks: dict) -> str:
    """
    Build multi-layer V1/V2/V3 track overlay filter complex string.

    Args:
        tracks: Dict mapping track identifier (e.g. 0, 1, 2 or 'V1', 'V2', 'V3')
                to a list of clip dicts or ResolvedClip objects.

    Returns:
        FFmpeg filter complex segment string with chained overlays and opacity, e.g.:
        [V1_output][V2_clip]overlay=x=0:y=0:enable='between(t,0,5)'[v12];[v12][V3_clip]overlay=x=10:y=20:enable='between(t,1,4)'[v123]
    """
    if not tracks:
        return ""

    def _track_sort_key(k: Any) -> int:
        if isinstance(k, int):
            return k
        s = str(k).strip()
        digits = "".join(ch for ch in s if ch.isdigit())
        return int(digits) if digits else 0

    sorted_keys = sorted(tracks.keys(), key=_track_sort_key)
    if len(sorted_keys) < 2:
        return ""

    base_key = sorted_keys[0]
    overlay_keys = sorted_keys[1:]

    base_clips = tracks[base_key]
    if not isinstance(base_clips, list):
        base_clips = [base_clips]

    # Resolve base stream label
    current_stream = None
    if base_clips:
        base_clip = base_clips[0]
        if isinstance(base_clip, str):
            lbl = base_clip.strip()
            current_stream = lbl if lbl.startswith("[") else f"[{lbl}]"
        elif isinstance(base_clip, dict):
            lbl = base_clip.get("label") or base_clip.get("stream_label") or base_clip.get("output_label")
            if lbl:
                lbl = str(lbl).strip()
                current_stream = lbl if lbl.startswith("[") else f"[{lbl}]"
        elif hasattr(base_clip, "label") and getattr(base_clip, "label"):
            lbl = str(getattr(base_clip, "label")).strip()
            current_stream = lbl if lbl.startswith("[") else f"[{lbl}]"

    if not current_stream:
        if isinstance(base_key, str) and base_key.strip():
            b_name = base_key.strip()
            if not b_name.endswith("_output"):
                b_name = f"{b_name}_output"
            current_stream = f"[{b_name}]"
        else:
            b_num = _track_sort_key(base_key)
            v_num = b_num if b_num > 0 else 1
            current_stream = f"[V{v_num}_output]"

    base_num = _track_sort_key(base_key)
    if base_num == 0:
        base_digit = "1"
    else:
        base_digit = str(base_num)
    accumulated_digits = base_digit

    filter_segments: List[str] = []

    for t_key in overlay_keys:
        clips = tracks[t_key]
        if not isinstance(clips, list):
            clips = [clips]

        t_num = _track_sort_key(t_key)
        if _track_sort_key(base_key) == 0:
            track_digit = str(t_num + 1)
        else:
            track_digit = str(t_num)

        for clip_idx, clip in enumerate(clips):
            raw_clip_label = None
            if isinstance(clip, str):
                raw_clip_label = clip.strip()
            elif isinstance(clip, dict):
                raw_clip_label = clip.get("label") or clip.get("stream_label") or clip.get("id")
            elif hasattr(clip, "label") and getattr(clip, "label"):
                raw_clip_label = getattr(clip, "label")
            elif hasattr(clip, "clip_id") and getattr(clip, "clip_id"):
                raw_clip_label = getattr(clip, "clip_id")

            if not raw_clip_label:
                if isinstance(t_key, str) and t_key.strip().upper().startswith("V"):
                    track_str = t_key.strip()
                else:
                    track_str = f"V{track_digit}"
                raw_clip_label = f"{track_str}_clip"

            raw_clip_label = str(raw_clip_label).strip()
            if raw_clip_label.startswith("[") and raw_clip_label.endswith("]"):
                clean_label = raw_clip_label[1:-1]
            else:
                clean_label = raw_clip_label

            # Timing
            start = 0.0
            end = None
            duration = None
            if isinstance(clip, dict):
                start = clip.get("start", clip.get("timeline_start", 0.0))
                end = clip.get("end", clip.get("timeline_end"))
                duration = clip.get("duration", clip.get("timeline_duration"))
            elif hasattr(clip, "timeline_start"):
                start = getattr(clip, "timeline_start", 0.0)
                end = getattr(clip, "timeline_end", None)
                duration = getattr(clip, "timeline_duration", None)

            try:
                start_f = float(start) if start is not None else 0.0
            except (ValueError, TypeError):
                start_f = 0.0

            if end is not None:
                try:
                    end_f = float(end)
                except (ValueError, TypeError):
                    end_f = start_f + 5.0
            elif duration is not None:
                try:
                    end_f = start_f + float(duration)
                except (ValueError, TypeError):
                    end_f = start_f + 5.0
            else:
                end_f = start_f + 5.0

            start_val = f"{start_f:g}"
            end_val = f"{end_f:g}"

            # Coordinates
            pos_x = 0
            pos_y = 0
            if isinstance(clip, dict):
                props = clip.get("properties", {}) if isinstance(clip.get("properties"), dict) else {}
                pos_x = clip.get("pos_x", clip.get("position_x", clip.get("x", props.get("pos_x", props.get("position_x", props.get("x", 0))))))
                pos_y = clip.get("pos_y", clip.get("position_y", clip.get("y", props.get("pos_y", props.get("position_y", props.get("y", 0))))))
            elif hasattr(clip, "properties") and isinstance(clip.properties, dict):
                pos_x = clip.properties.get("pos_x", clip.properties.get("position_x", clip.properties.get("x", 0)))
                pos_y = clip.properties.get("pos_y", clip.properties.get("position_y", clip.properties.get("y", 0)))

            if isinstance(pos_x, (int, float)):
                pos_x_str = f"{pos_x:g}"
            else:
                pos_x_str = str(pos_x) if pos_x is not None else "0"

            if isinstance(pos_y, (int, float)):
                pos_y_str = f"{pos_y:g}"
            else:
                pos_y_str = str(pos_y) if pos_y is not None else "0"

            # Opacity
            opacity = 1.0
            if isinstance(clip, dict):
                props = clip.get("properties", {}) if isinstance(clip.get("properties"), dict) else {}
                opacity = clip.get("opacity", props.get("opacity", 1.0))
            elif hasattr(clip, "properties") and isinstance(clip.properties, dict):
                opacity = clip.properties.get("opacity", getattr(clip, "opacity", 1.0))
            elif hasattr(clip, "opacity"):
                opacity = getattr(clip, "opacity", 1.0)

            try:
                opacity_val = float(opacity) if opacity is not None else 1.0
            except (ValueError, TypeError):
                opacity_val = 1.0

            # Opacity filter if < 1.0: format=yuva420p,colorchannelmixer=aa={opacity}
            if opacity_val < 1.0:
                alpha_label = f"{clean_label}_alpha"
                filter_segments.append(
                    f"[{clean_label}]format=yuva420p,colorchannelmixer=aa={opacity_val:g}[{alpha_label}]"
                )
                overlay_input = f"[{alpha_label}]"
            else:
                overlay_input = f"[{clean_label}]"

            # Chained output label
            accumulated_digits += track_digit
            if len(clips) > 1:
                out_label = f"v{accumulated_digits}_{clip_idx}"
            else:
                out_label = f"v{accumulated_digits}"

            filter_segments.append(
                f"{current_stream}{overlay_input}overlay=x={pos_x_str}:y={pos_y_str}:enable='between(t,{start_val},{end_val})'[{out_label}]"
            )
            current_stream = f"[{out_label}]"

    return ";".join(filter_segments)


def _effective_speed(props: Dict[str, Any], source_duration: float,
                     timeline_duration: float) -> float:
    """Playback speed for a clip: explicit properties.speed wins.

    Falls back to source/timeline ratio for producers that only encoded
    speed in durations.  Clamped to the atempo-chainable range.
    """
    raw = props.get("speed") if isinstance(props, dict) else None
    try:
        speed = float(raw) if raw is not None else 0.0
    except (TypeError, ValueError):
        speed = 0.0
    if not math.isfinite(speed) or speed <= 0:
        speed = source_duration / timeline_duration if timeline_duration > 0 else 1.0
    return max(0.1, min(10.0, speed))


def _speed_ramp_setpts(props: Dict[str, Any], source_duration: float) -> Optional[str]:
    """Piecewise speed-ramp setpts expression, or None.

    properties.speed_ramp = {start, mid, end, segments:[f1,f2,f3]} with
    segment fractions of the *source* span.  Output PTS is the integral
    of 1/speed over input time T, so each piece is linear in T.
    """
    ramp = props.get("speed_ramp") if isinstance(props, dict) else None
    if not isinstance(ramp, dict) or source_duration <= 0:
        return None
    try:
        speeds = [float(ramp[k]) for k in ("start", "mid", "end")]
        fracs = [float(f) for f in ramp.get("segments", [0.3, 0.4, 0.3])]
    except (KeyError, TypeError, ValueError):
        raise ValueError("Clip has invalid speed_ramp")
    if len(fracs) != 3 or any(not math.isfinite(v) or v <= 0
                              for v in speeds + fracs):
        raise ValueError("Clip has invalid speed_ramp")
    total_frac = sum(fracs)
    bounds = [0.0]
    for f in fracs:
        bounds.append(bounds[-1] + source_duration * f / total_frac)
    # cumulative output time at each bound
    out_bounds = [0.0]
    for i, sp in enumerate(speeds):
        out_bounds.append(out_bounds[-1] + (bounds[i + 1] - bounds[i]) / sp)
    expr = (f"if(lt(T,{bounds[1]:g}),T/{speeds[0]:g},"
            f"if(lt(T,{bounds[2]:g}),{out_bounds[1]:g}+(T-{bounds[1]:g})/{speeds[1]:g},"
            f"{out_bounds[2]:g}+(T-{bounds[2]:g})/{speeds[2]:g}))")
    return f"setpts='({expr})/TB'"


class TimelineCompiler:
    """Compile timeline JSON to FFmpeg command."""

    def __init__(self):
        self._input_index = 0
        self._filter_index = 0

    def apply_xfade_transitions(self, clips: list, transitions: list, durations: list = None) -> str:
        """Chained FFmpeg xfade filter complex builder."""
        return apply_xfade_transitions(clips, transitions, durations)

    def build_chromakey_filter(self, clip: Any = None, chroma_settings: Any = None) -> str:
        """Build chromakey filter string from settings."""
        return build_chromakey_filter(clip, chroma_settings)

    def build_multitrack_overlay(self, tracks: dict) -> str:
        """Build multi-layer V1/V2/V3 track overlay filter complex string."""
        return build_multitrack_overlay(tracks)

    # --- Font & drawtext helpers ---

    # Common font filename mappings (family name -> filename)
    _FONT_FILE_MAP: Dict[str, str] = {
        "arial": "arial.ttf",
        "arial bold": "arialbd.ttf",
        "helvetica": "Helvetica.ttf",
        "times new roman": "times.ttf",
        "courier new": "cour.ttf",
        "roboto": "Roboto-Regular.ttf",
        "roboto bold": "Roboto-Bold.ttf",
    }

    @staticmethod
    def _get_system_font_dirs() -> List[str]:
        """Return standard system font directories for the current OS."""
        system = platform.system()
        if system == "Windows":
            windir = os.environ.get("WINDIR", r"C:\Windows")
            return [os.path.join(windir, "Fonts")]
        elif system == "Darwin":
            return [
                "/System/Library/Fonts",
                "/Library/Fonts",
                os.path.expanduser("~/Library/Fonts"),
            ]
        else:  # Linux / other
            return [
                "/usr/share/fonts",
                "/usr/local/share/fonts",
                os.path.expanduser("~/.local/share/fonts"),
            ]

    @classmethod
    def _resolve_font_path(cls, font_family: str) -> Optional[str]:
        """
        Resolve a font family name to an absolute .ttf path.

        Returns the path if found, or None to let FFmpeg use fontconfig fallback.
        """
        if not font_family:
            font_family = "Arial"
        filename = cls._FONT_FILE_MAP.get(font_family.lower())
        if not filename:
            # Try "<family>.ttf" as a guess
            filename = font_family.replace(" ", "") + ".ttf"

        for font_dir in cls._get_system_font_dirs():
            candidate = os.path.join(font_dir, filename)
            if os.path.isfile(candidate):
                return candidate

        # Windows fallback: Arial.ttf to avoid Fontconfig error crash
        if platform.system() == "Windows":
            windir = os.environ.get("WINDIR", r"C:\Windows")
            arial_candidate = os.path.join(windir, "Fonts", "arial.ttf")
            if os.path.isfile(arial_candidate):
                return arial_candidate

        # Not found — return None so caller can use `font` param instead
        return None

    @staticmethod
    def _escape_drawtext(text: str) -> str:
        """
        Escape text for FFmpeg drawtext filter.

        FFmpeg drawtext requires escaping of: \\ : ' and % (expansion:
        a stray % in "50% OFF" kills the render; drawtext is built
        with expansion=none so % stays literal).
        The escaping order matters — backslashes first.
        """
        text = text.replace("\\", "\\\\")
        text = text.replace(":", "\\:")
        text = text.replace("'", "'\\\\\\''")
        return text

    @staticmethod
    def _escape_filter_path(path: str) -> str:
        """
        Escape a file path for FFmpeg filter option.

        On Windows, forward-slashes are safer inside FFmpeg filters.
        Colons (e.g. C:\\) must also be escaped.
        """
        # Normalise to forward slashes (works cross-platform in FFmpeg)
        path = path.replace("\\", "/")
        # Escape colons for drawtext/lut3d filter syntax
        path = path.replace(":", "\\:")
        return path

    def compile(
        self,
        timeline_json: Dict[str, Any],
        resolved_clips: List[ResolvedClip],
        output_settings: Dict[str, Any],
        graphics_layers: Optional[List[Any]] = None,
    ) -> CompileResult:
        """
        Compile timeline to FFmpeg arguments.

        Args:
            timeline_json: The timeline JSON from Phase 4
            resolved_clips: List of clips with resolved source paths
            output_settings: Dict with width, height, fps, codec, crf, preset, etc.
            graphics_layers: Optional list of GraphicsLayer model instances or dicts

        Returns:
            CompileResult with FFmpeg inputs, filter_complex, and output options
        """
        for clip in resolved_clips:
            values = (clip.source_start, clip.source_end, clip.source_duration,
                      clip.timeline_start, clip.timeline_end, clip.timeline_duration)
            if not all(math.isfinite(v) for v in values):
                raise ValueError(f"Clip {clip.clip_id} has non-finite timing")
            if (clip.source_start < 0 or clip.timeline_start < 0
                    or clip.source_duration <= 0 or clip.timeline_duration <= 0
                    or not math.isclose(clip.source_end - clip.source_start, clip.source_duration, abs_tol=1e-6)
                    or not math.isclose(clip.timeline_end - clip.timeline_start, clip.timeline_duration, abs_tol=1e-6)):
                raise ValueError(f"Clip {clip.clip_id} has invalid timing")
            if clip.track_type not in {"video", "audio"}:
                raise ValueError(f"Unsupported track type: {clip.track_type}")
        # Only explicit audio tracks are mixed; video input audio is not auto-mapped.
        # Group clips by track type
        video_clips = [c for c in resolved_clips if c.track_type == "video"]
        audio_clips = [c for c in resolved_clips if c.track_type == "audio"]

        # Build inputs
        all_inputs = []
        all_input_options = []

        # Add video inputs
        for clip in video_clips:
            all_inputs.append(clip.source_path)
            ext = os.path.splitext(clip.source_path)[1].lower()
            if ext in IMAGE_EXTENSIONS:
                # Phase 15: Still image → zoompan generates frames, so do not loop input
                all_input_options.append([
                    "-t", str(clip.timeline_duration),
                ])
            else:
                all_input_options.append([
                    "-ss", str(clip.source_start),
                    "-t", str(clip.source_duration),
                    "-avoid_negative_ts", "make_zero",
                ])

        # Add audio inputs
        for clip in audio_clips:
            all_inputs.append(clip.source_path)
            all_input_options.append([
                "-ss", str(clip.source_start),
                "-t", str(clip.source_duration),
                "-avoid_negative_ts", "make_zero",
            ])

        # Extract audio metadata for effects
        metadata = timeline_json.get("metadata", {})
        if not isinstance(metadata, dict):
            metadata = {}
        audio_meta = metadata.get("audio", {})
        if not isinstance(audio_meta, dict):
            audio_meta = {}
        audio_settings = timeline_json.get("audio_settings", {})
        if not isinstance(audio_settings, dict):
            audio_settings = {}
        
        apply_normalize = audio_meta.get("normalize", audio_settings.get("normalize", False))
        apply_ducking = audio_meta.get("ducking", audio_settings.get("ducking", False))
        # Mixer master (canonical: audio_settings.master_volume/master_muted)
        master_volume = audio_settings.get("master_volume", audio_meta.get("master_volume", 1.0))
        try:
            master_volume = float(master_volume)
        except (TypeError, ValueError):
            raise ValueError("audio_settings.master_volume is not a number")
        if not math.isfinite(master_volume) or master_volume < 0:
            raise ValueError("audio_settings.master_volume must be finite and >= 0")
        if audio_settings.get("master_muted", audio_meta.get("master_muted", False)):
            master_volume = 0.0

        # Extract video color metadata (supports color_correction, color_settings, and color_grading / color_wheels)
        video_meta = metadata.get("video", {})
        # Canonical timeline preset location: color_settings. Legacy
        # color_meta (pre-Gap-1 writer) is honoured underneath it so a
        # timeline compiled without normalisation still renders its grade.
        global_color_meta = dict(timeline_json.get("color_meta") or {})
        global_color_meta.update(dict(
            video_meta.get("color_correction")
            or video_meta.get("color")
            or timeline_json.get("color_settings")
            or {}
        ))
        color_grading = timeline_json.get("color_grading") or {}
        if isinstance(color_grading, dict) and color_grading:
            if "exposure" in color_grading and color_grading["exposure"] is not None:
                exp = float(color_grading["exposure"])
                if abs(exp) > 1e-4 and "brightness" not in global_color_meta:
                    global_color_meta["brightness"] = max(-1.0, min(1.0, exp * 0.25))
            if "contrast" in color_grading and color_grading["contrast"] is not None and "contrast" not in global_color_meta:
                c_ui = float(color_grading["contrast"])
                global_color_meta["contrast"] = max(0.1, min(3.0, 1.0 + (c_ui / 100.0)))
            if "saturation" in color_grading and color_grading["saturation"] is not None and "saturation" not in global_color_meta:
                global_color_meta["saturation"] = float(color_grading["saturation"])
            if "color_wheels" in color_grading and isinstance(color_grading["color_wheels"], dict):
                global_color_meta["color_wheels"] = color_grading["color_wheels"]
            if color_grading.get("lut") and "lut" not in global_color_meta and "lut_path" not in global_color_meta:
                global_color_meta["lut"] = color_grading["lut"]

        # Extract graphics layers for text overlays (Phase 14 & Task 3)
        if graphics_layers is None:
            graphics_layers = timeline_json.get("graphics_layers") or timeline_json.get("layers") or []

        clips_max = max([c.timeline_end for c in resolved_clips] + [0.0])

        def _get_gl_end(g):
            if isinstance(g, dict):
                st = float(g.get("start_time", 0.0) or 0.0)
                dur = float(g.get("duration", 5.0) or 5.0)
            else:
                st = float(getattr(g, "start_time", 0.0) or 0.0)
                dur = float(getattr(g, "duration", 5.0) or 5.0)
            return st + dur

        graphics_max = max([_get_gl_end(g) for g in graphics_layers] + [0.0]) if graphics_layers else 0.0
        total_duration = max(clips_max, graphics_max, float(timeline_json.get("total_duration", 0)))
        if not math.isfinite(total_duration) or total_duration <= 0:
            raise ValueError("Timeline must have a finite positive duration")
        # Build filter complex
        filter_complex, has_video, has_audio = self._build_filter_complex(
            video_clips, audio_clips, output_settings, apply_normalize, apply_ducking,
            global_color_meta, graphics_layers, total_duration,
            master_volume=master_volume,
        )

        # Build output mapping
        output_mapping = []
        if has_video:
            output_mapping.extend(["-map", "[video_out]"])
        if has_audio:
            output_mapping.extend(["-map", "[audio_out]"])

        # Build output options
        output_options = self._build_output_options(output_settings, total_duration)
        output_options.extend(["-t", str(total_duration)])

        return CompileResult(
            ffmpeg_inputs=FFmpegInputs(
                inputs=all_inputs,
                input_options=all_input_options,
                filter_complex=filter_complex,
                output_mapping=output_mapping,
                output_options=output_options,
            ),
            total_duration=total_duration,
            video_track_count=len({c.track_index for c in video_clips}),
            audio_track_count=len({c.track_index for c in audio_clips}),
        )

    def _build_output_options(
        self, settings: Dict[str, Any], total_duration: float = 0.0
    ) -> List[str]:
        """Build FFmpeg output options from settings."""
        opts = []

        # Hardware acceleration (avoid passing software default "libx264" to hw encoders)
        hwaccel = settings.get("hwaccel")
        req_codec = settings.get("video_codec")
        hw_codec_map = {
            "nvenc": "h264_nvenc",
            "qsv": "h264_qsv",
            "amf": "h264_amf",
            "videotoolbox": "h264_videotoolbox",
        }
        if hwaccel in hw_codec_map:
            hw_codec = hw_codec_map[hwaccel] if not req_codec or req_codec == "libx264" else req_codec
            opts.extend(["-c:v", hw_codec])
            if settings.get("video_bitrate"):
                opts.extend(["-b:v", settings["video_bitrate"]])
            elif hwaccel == "nvenc":
                opts.extend(["-cq", str(settings.get("crf", 23))])
            elif hwaccel == "qsv":
                opts.extend(["-global_quality", str(settings.get("crf", 23))])
            elif hwaccel == "amf":
                opts.extend(["-rc", "cqp", "-qp_i", str(settings.get("crf", 23))])
            else:
                opts.extend(["-q:v", str(settings.get("crf", 50))])
            if hwaccel == "nvenc":
                opts.extend(["-preset", settings.get("preset", "p4") if settings.get("preset") not in {None, "ultrafast", "veryfast"} else "p4"])
            elif hwaccel in {"qsv", "amf"}:
                opts.extend(["-preset", "balanced" if hwaccel == "amf" else "medium"])
        else:
            # Video codec (software)
            opts.extend(["-c:v", req_codec or "libx264"])

            # CRF or bitrate
            if settings.get("video_bitrate"):
                opts.extend(["-b:v", settings["video_bitrate"]])
            else:
                opts.extend(["-crf", str(settings.get("crf", 23))])

            # Encoder preset.  Decision (live 431s/1080p export): the
            # software "medium" preset (and slower) makes long-form renders
            # impractical -- hours of CPU for a marginal size gain at the
            # same CRF.  For timelines over 180s, cap slow software presets
            # at "veryfast" (same CRF quality target, modestly larger file,
            # several times faster).  Explicit fast presets and hardware
            # encoder presets above are untouched; short renders keep the
            # exact preset the user/preset-table chose.
            preset = settings.get("preset", "medium")
            if total_duration > 180 and preset in {"medium", "slow", "slower", "veryslow"}:
                preset = "veryfast"
            opts.extend(["-preset", preset])

        # Pixel format
        opts.extend(["-pix_fmt", settings.get("pixel_format", "yuv420p")])

        # Audio codec
        opts.extend(["-c:a", settings.get("audio_codec", "aac")])

        # Audio bitrate
        opts.extend(["-b:a", settings.get("audio_bitrate", "128k")])

        # Audio sample rate
        if settings.get("audio_sample_rate"):
            opts.extend(["-ar", str(settings["audio_sample_rate"])])

        # Fast start for web playback
        opts.extend(["-movflags", "+faststart"])

        # Threads
        opts.extend(["-threads", "2"])

        return opts

    # --- Phase 16: Generic effect system ---

    # Maps known effect names to FFmpeg filter builders.
    # Each builder receives the effect dict and returns an FFmpeg filter string.
    _EFFECT_MAP: Dict[str, Any] = {
        "BLUR": lambda e: (
            f"boxblur=luma_radius={e.get('intensity') if e.get('intensity') is not None else e.get('radius', 2)}:luma_power=1"
        ),
        "SHARPEN": lambda e: (
            f"unsharp=luma_msize_x=5:luma_msize_y=5:luma_amount={e.get('intensity') if e.get('intensity') is not None else e.get('luma_amount', 1.0)}"
        ),
        "VIGNETTE": lambda e: (
            f"vignette=PI/4*{e.get('intensity') if e.get('intensity') is not None else 0.5}"
        ),
        "FILM_GRAIN": lambda e: (
            f"noise=alls={e.get('intensity') if e.get('intensity') is not None else 20}:allf=t+u"
        ),
        "GLOW": lambda e: (
            f"gblur=sigma={e.get('intensity') if e.get('intensity') is not None else e.get('radius', 10)}:steps=2"
        ),
        "SPEED_RAMP": lambda e: (
            f"setpts={e.get('factor') if e.get('factor') is not None else (e.get('intensity') if e.get('intensity') is not None else 1.0)}*PTS"
        ),
        "CHROMA_KEY": lambda e: (
            build_chromakey_filter(None, e)
        ),
        "STABILIZE": lambda e: "deshake",
        "BRIGHTNESS": lambda e: (
            f"eq=brightness={(float(e.get('intensity', 1.0)) - 0.5):g}"
        ),
        "CONTRAST": lambda e: (
            f"eq=contrast={(float(e.get('intensity', 1.0)) * 2):g}"
        ),
        # 3D effect animation (not 3D character generation): overscale,
        # animated crop pan (parallax drift) + static perspective tilt.
        # Depth is a gradient/segmentation-free fallback: the whole frame
        # drifts with a perspective keystone, labelled as effect only.
        "PARALLAX_3D": lambda e: (
            "scale=trunc(iw*1.24/2)*2:trunc(ih*1.24/2)*2,"
            # Even crop size: iw/1.24 at 1920x1080 gave 1919x1079 and
            # xfade rejected the odd-size second input (kids kahani
            # 16:9 export fail, 2026-12-28).
            "crop=w='trunc(iw/1.24/2)*2':h='trunc(ih/1.24/2)*2':"
            "x='(in_w-out_w)/2+(in_w-out_w)/4*sin(t*1.4)':"
            "y='(in_h-out_h)/2+(in_h-out_h)/6*cos(t*1.1)',"
            "perspective=x0='W*0.035':y0=0:x1='W*0.965':y1=0:"
            "x2=0:y2=H:x3=W:y3=H:interpolation=linear"
        ),
        "PERSPECTIVE_TILT": lambda e: (
            "perspective=x0='W*0.03':y0=0:x1='W*0.97':y1=0:"
            "x2=0:y2=H:x3=W:y3=H:interpolation=linear"
        ),
        "ORBIT_3D": lambda e: (
            "scale=trunc(iw*1.3/2)*2:trunc(ih*1.3/2)*2,"
            "crop=w='trunc(iw/1.3/2)*2':h='trunc(ih/1.3/2)*2':"
            "x='(in_w-out_w)/2+(in_w-out_w)/3*sin(t*0.9)':"
            "y='(in_h-out_h)/2+(in_h-out_h)/5*cos(t*0.9)'"
        ),
    }

    def _build_clip_effects(self, props: Dict[str, Any]) -> List[str]:
        """
        Read clip properties['effects'] and return a list of FFmpeg filter strings.

        Expected format in clip properties:
            "effects": [
                {"type": "BLUR", "intensity": 4},
                {"type": "SHARPEN", "intensity": 1.5},
                {"type": "VIGNETTE", "intensity": 0.5},
                {"type": "FILM_GRAIN", "intensity": 25},
            ]
        """
        effects = props.get("effects", [])
        filters: List[str] = []
        for effect in effects:
            eff_dict = dict(effect)
            if "params" in effect and isinstance(effect["params"], dict):
                for k, v in effect["params"].items():
                    eff_dict.setdefault(k, v)
            if "parameters" in effect and isinstance(effect["parameters"], dict):
                for k, v in effect["parameters"].items():
                    eff_dict.setdefault(k, v)
            if not eff_dict.get("enabled", True):
                continue
            effect_type = (eff_dict.get("type") or eff_dict.get("effect_type") or "").upper().replace("-", "_")
            builder = self._EFFECT_MAP.get(effect_type)
            if builder:
                filters.append(builder(eff_dict))
        return filters


    def _build_filter_complex(
        self,
        video_clips: List[ResolvedClip],
        audio_clips: List[ResolvedClip],
        output_settings: Dict[str, Any],
        apply_normalize: bool,
        apply_ducking: bool,
        global_color_meta: Dict[str, Any] = None,
        graphics_layers: List[Dict[str, Any]] = None,
        total_duration: float = 0.0,
        master_volume: float = 1.0,
    ) -> Tuple[str, bool, bool]:
        """Build the FFmpeg filter complex string."""
        if global_color_meta is None:
            global_color_meta = {}
        if graphics_layers is None:
            graphics_layers = []
        filter_parts = []
        video_filter_labels = []

        sorted_video_clips = sorted(video_clips, key=lambda c: (c.track_index, c.timeline_start, c.sequence_order))

        has_video = bool(sorted_video_clips or graphics_layers)

        if has_video:
            all_clips = video_clips + audio_clips
            clips_max = max([c.timeline_end for c in all_clips] + [0.0]) if all_clips else 0.0

            def _get_gl_end(g):
                if isinstance(g, dict):
                    st = float(g.get("start_time", 0.0) or 0.0)
                    dur = float(g.get("duration", 5.0) or 5.0)
                else:
                    st = float(getattr(g, "start_time", 0.0) or 0.0)
                    dur = float(getattr(g, "duration", 5.0) or 5.0)
                return st + dur

            graphics_max = max([_get_gl_end(g) for g in graphics_layers] + [0.0]) if graphics_layers else 0.0
            total_duration = max(total_duration, clips_max, graphics_max) or 1.0

            for i, clip in enumerate(sorted_video_clips):
                # We need the original input index from `video_clips` order
                input_idx = video_clips.index(clip)
                label = f"v{i}_prep"
                
                props = clip.properties
                # Canonical per-clip grade: properties.color_grading
                color_meta = (props.get("color_grading") or props.get("color_correction")
                              or props.get("color") or {})
                if not isinstance(color_meta, dict):
                    color_meta = {}
                
                # 1. Color correction
                eq_params = []
                if "brightness" in color_meta:
                    eq_params.append(f"brightness={color_meta['brightness']}")
                if "contrast" in color_meta:
                    eq_params.append(f"contrast={color_meta['contrast']}")
                if "saturation" in color_meta:
                    eq_params.append(f"saturation={color_meta['saturation']}")
                
                color_filter = ""
                if eq_params:
                    color_filter += f"eq={':'.join(eq_params)},"
                    
                temperature = str(color_meta.get("temperature", "")).lower()
                if temperature == "warm":
                    color_filter += "colortemperature=temperature=4500,"
                elif temperature == "cold":
                    color_filter += "colortemperature=temperature=7500,"
                if "lut_path" in color_meta:
                    lut_escaped = self._escape_filter_path(color_meta['lut_path'])
                    color_filter += f"lut3d=file='{lut_escaped}',"
                elif "lut" in color_meta:
                    lut_escaped = self._escape_filter_path(color_meta['lut'])
                    color_filter += f"lut3d=file='{lut_escaped}',"

                # 2. Scale & Pad
                w = output_settings['width']
                h = output_settings['height']
                fps = output_settings.get('fps', 30)

                prep_filters = ["setpts=PTS-STARTPTS"]
                if os.path.splitext(clip.source_path)[1].lower() not in IMAGE_EXTENSIONS:
                    # properties.speed is canonical when present (0.5 =
                    # slow motion -> setpts=2*PTS); otherwise fall back to
                    # the source/timeline ratio.  Never both: auto-editor
                    # writes speed AND matching durations, so multiplying
                    # would double-apply.
                    ramp_filter = _speed_ramp_setpts(props, clip.source_duration)
                    if ramp_filter:
                        prep_filters.append(ramp_filter)
                    else:
                        eff_speed = _effective_speed(props, clip.source_duration,
                                                     clip.timeline_duration)
                        prep_filters.append(f"setpts={1.0 / eff_speed:g}*PTS")

                # Phase 15: Ken Burns zoompan for still-image inputs
                ext = os.path.splitext(clip.source_path)[1].lower()
                nested = props.get("nested_zoom")
                if ext in IMAGE_EXTENSIONS and nested:
                    # Photo-inside-photo: masked composite + seamless
                    # loop zoom, spliced as a graph at combine time.
                    validate_nested_zoom(nested)
                    prep_filters.append("__NESTED_ZOOM__")
                elif ext in IMAGE_EXTENSIONS:
                    ken = props.get("ken_burns", {})
                    zoom_start = ken.get("zoom_start", 1.0)
                    zoom_end = ken.get("zoom_end", 1.2)
                    pan_x = ken.get("pan_x", "iw/2-(iw/zoom/2)")
                    pan_y = ken.get("pan_y", "ih/2-(ih/zoom/2)")
                    total_frames = int(clip.timeline_duration * fps)
                    # Linear zoom interpolation across the clip duration
                    zoom_expr = f"{zoom_start}+({zoom_end}-{zoom_start})*on/{max(total_frames, 1)}"
                    # Cover-crop to the output aspect BEFORE zoompan:
                    # zoompan's s=WxH otherwise stretches a landscape
                    # still into a vertical frame (circles -> ellipses).
                    # Scale so both dims cover 2x output, centre-crop to
                    # exactly 2x, then zoompan down to WxH.
                    prep_filters.append(
                        f"scale=w='if(gt(iw/ih,{w}/{h}),-2,{2 * w})'"
                        f":h='if(gt(iw/ih,{w}/{h}),{2 * h},-2)',"
                        f"crop={2 * w}:{2 * h}"
                    )
                    prep_filters.append(
                        f"zoompan=z='{zoom_expr}':x='{pan_x}':y='{pan_y}'"
                        f":d={total_frames}:s={w}x{h}:fps={fps}"
                    )

                # 2. Scale & Pad / Smart Auto-Reframe Crop
                smart_crop = props.get("smart_crop") or output_settings.get("smart_crop", {})
                if isinstance(smart_crop, dict) and smart_crop.get("enabled") and not nested:
                    center_x = float(smart_crop.get("center_x", 0.5))
                    prep_filters.extend([
                        f"crop=w='min(iw,ih*{w}/{h})':h='min(ih,iw*{h}/{w})':x='min(max(0,iw*{center_x}-(min(iw,ih*{w}/{h}))/2),iw-(min(iw,ih*{w}/{h})))':y='(ih-min(ih,iw*{h}/{w}))/2'",
                        f"scale={w}:{h}",
                        "setsar=1",
                        f"fps={fps}"
                    ])
                else:
                    # Transform/PiP scale: properties.scale_x/scale_y are
                    # fractions of the output frame (PiP writes 0.25-0.5).
                    try:
                        scale_x = float(props.get("scale_x", 1.0) or 1.0)
                        scale_y = float(props.get("scale_y", 1.0) or 1.0)
                    except (TypeError, ValueError):
                        raise ValueError(f"Clip {clip.clip_id} has invalid scale")
                    if not (math.isfinite(scale_x) and math.isfinite(scale_y)) or scale_x <= 0 or scale_y <= 0:
                        raise ValueError(f"Clip {clip.clip_id} has invalid scale")
                    if abs(scale_x - 1.0) > 1e-6 or abs(scale_y - 1.0) > 1e-6:
                        tw = max(2, int(round(w * scale_x)) // 2 * 2)
                        th = max(2, int(round(h * scale_y)) // 2 * 2)
                        prep_filters.extend([
                            f"scale={tw}:{th}:force_original_aspect_ratio=decrease",
                            f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2",
                            "setsar=1",
                            f"fps={fps}"
                        ])
                    elif nested and ext in IMAGE_EXTENSIONS:
                        pass  # nested composite already fills the frame
                    else:
                        # Full-frame fill (business-ad fix): blurred
                        # background fill instead of black letterbox bars.
                        # Marker is spliced into a split/overlay graph at
                        # combine time below.
                        prep_filters.append(f"__BLUR_FILL_{w}x{h}_{fps}__")
                
                # Rulebook punch-in zoom (properties.punch_in {from,to,
                # seconds}): scale expression per frame, centre crop.
                punch = props.get("punch_in")
                if isinstance(punch, dict) and not nested:
                    try:
                        z_from = float(punch.get("from", 1.0))
                        z_to = float(punch.get("to", 1.18))
                        z_secs = float(punch.get("seconds", 0.35))
                    except (TypeError, ValueError):
                        raise ValueError(f"Clip {clip.clip_id} has invalid punch_in")
                    if not all(math.isfinite(v) for v in (z_from, z_to, z_secs)) \
                            or z_from <= 0 or z_to <= 0 or z_secs <= 0:
                        raise ValueError(f"Clip {clip.clip_id} has invalid punch_in")
                    zoom_expr = (f"{z_from:g}+({z_to - z_from:g})"
                                 f"*min(1,t/{z_secs:g})")
                    prep_filters.extend([
                        f"scale=w='{w}*({zoom_expr})':h='{h}*({zoom_expr})'"
                        ":eval=frame",
                        f"crop={w}:{h}",
                    ])

                if color_filter:
                    prep_filters.append(color_filter.rstrip(","))
                    
                # 3. Format & Opacity.  Alpha sirf tab jab sach me chahiye
                # (opacity/chroma/rotate/blend): yuva420p par chained xfade
                # fade alpha ko 0 kar deta hai aur baaki video kaala ho
                # jaata hai (business-ad image clips par pakda gaya).
                needs_alpha = (
                    "opacity" in props or "rotate" in props
                    or "rotation" in props or props.get("chroma_key")
                    or props.get("chromakey") or props.get("chroma_key_color")
                    or str(props.get("blend_mode") or "normal").lower() != "normal")
                prep_filters.append(
                    "format=yuva420p" if needs_alpha else "format=yuv420p")

                if "opacity" in props:
                    try:
                        opacity = float(props["opacity"])
                    except (TypeError, ValueError):
                        raise ValueError(f"Clip {clip.clip_id} has invalid opacity")
                    if not math.isfinite(opacity):
                        raise ValueError(f"Clip {clip.clip_id} has invalid opacity")
                    opacity = max(0.0, min(1.0, opacity))
                    prep_filters.append(f"colorchannelmixer=aa={opacity:g}")

                # 4. Rotate
                if "rotate" in props or "rotation" in props:
                    angle = props.get("rotate", props.get("rotation"))
                    # Convert degrees to radians for rotate filter
                    prep_filters.append(f"rotate={angle}*PI/180:c=none:ow=rotw({angle}*PI/180):oh=roth({angle}*PI/180)")

                # Phase 16: Apply generic clip effects
                effect_filters = self._build_clip_effects(props)
                prep_filters.extend(effect_filters)
                # Effects (parallax/orbit crop) frame size badal dete
                # hain; xfade chain ko har input bilkul output size ka
                # chahiye warna render fail hota hai (1919x1079 vs
                # 1920x1080).  Full-frame clip ko wapas output size par
                # scale karo; PiP (scale_x/y != 1) chhodo.
                if effect_filters and not nested:
                    try:
                        _sx = float(props.get("scale_x", 1.0) or 1.0)
                        _sy = float(props.get("scale_y", 1.0) or 1.0)
                    except (TypeError, ValueError):
                        _sx = _sy = 1.0
                    if abs(_sx - 1.0) <= 1e-6 and abs(_sy - 1.0) <= 1e-6:
                        prep_filters.extend([f"scale={w}:{h}", "setsar=1"])

                # 5. Chroma Key
                ck = props.get("chroma_key") or props.get("chromakey")
                if ck:
                    prep_filters.append(build_chromakey_filter(clip, ck))
                elif props.get("chroma_key_color"):
                    prep_filters.append(build_chromakey_filter(clip, {"color": props["chroma_key_color"]}))

                # Check if adjacent base-track clips have transitions defined
                track_0_clips = [c for c in sorted_video_clips if getattr(c, "track_index", 0) == 0]
                has_xfade = False
                track_0_transitions = []
                if len(track_0_clips) >= 2:
                    for c in track_0_clips[:-1]:
                        t = c.properties.get("transition")
                        track_0_transitions.append(t)
                        if t and (
                            (isinstance(t, str) and t.lower() != "none") or
                            (isinstance(t, dict) and t.get("type", t.get("transition_type", "none")).lower() != "none") or
                            (hasattr(t, "type") and str(getattr(t, "type", "none")).lower() != "none") or
                            (hasattr(t, "transition_type") and str(getattr(t, "transition_type", "none")).lower() != "none")
                        ):
                            has_xfade = True

                # Shift timestamps to match timeline_start (if not handled by xfade)
                prep_filters.append(f"trim=duration={clip.timeline_duration}")
                # xfade dusre input ke PTS ko absolute timeline maanta hai:
                # clip ko uske timeline_start par rakho, warna dusra clip
                # apni duration par khatm ho jaata hai aur baaki video
                # kaala pad jaata hai (business-ad par pakda gaya).
                prep_filters.append(
                    f"setpts=PTS-STARTPTS+{clip.timeline_start}/TB")
                if has_xfade and getattr(clip, "track_index", 0) == 0:
                    prep_filters.append(f"fps={fps}")
                    prep_filters.append("settb=AVTB")
                    # xfade ko pehle stream me offset+duration se aage
                    # frames chahiye; exact-end par chain truncate hokar
                    # baaki video kaala pad jaata hai.  Clone-pad do.
                    prep_filters.append(
                        "tpad=stop_mode=clone:stop_duration=1")

                # Combine prep filters (splice blurred-fill graph if marked)
                nz_at = next((j for j, f in enumerate(prep_filters)
                              if f == "__NESTED_ZOOM__"), None)
                fill_at = next((j for j, f in enumerate(prep_filters)
                                if f.startswith("__BLUR_FILL_")), None)
                if nz_at is not None:
                    pre = prep_filters[:nz_at]
                    post = prep_filters[nz_at + 1:]
                    # setpts before the loop would shift the still's
                    # pts; the composite builder loops from t=0 and the
                    # post chain trims/shifts to the timeline.
                    pre = [f for f in pre if not f.startswith("setpts=")]
                    cfg = validate_nested_zoom(props["nested_zoom"])
                    graph_in = f"nzsrc{i}"
                    pre_chain = (",".join(pre) + ",") if pre else ""
                    post_chain = ("," + ",".join(post)) if post else ""
                    filter_parts.append(
                        f"[{input_idx}:v]{pre_chain}null[{graph_in}]")
                    filter_parts.append(nested_zoom_filter(
                        f"[{graph_in}]", f"nzout{i}", width=w, height=h,
                        fps=fps, duration=clip.timeline_duration,
                        prefix=f"c{i}_",
                        inner_scale=cfg["inner_scale"],
                        levels=int(cfg["levels"]),
                        border_frac=cfg["border_frac"]))
                    filter_parts.append(
                        f"[nzout{i}]null{post_chain}[{label}]")
                elif fill_at is None:
                    filter_parts.append(
                        f"[{input_idx}:v]{','.join(prep_filters)}[{label}]")
                else:
                    pre = prep_filters[:fill_at]
                    post = prep_filters[fill_at + 1:]
                    pre_chain = (",".join(pre) + ",") if pre else ""
                    post_chain = ("," + ",".join(post)) if post else ""
                    filter_parts.append(
                        f"[{input_idx}:v]{pre_chain}split=2"
                        f"[fillbg{i}][fillfg{i}];"
                        # Downscale before blur: full-res gblur on
                        # 1080x1920 x many clips OOM/timeout karta hai;
                        # chhota blur upscale par waisa hi dikhta hai.
                        f"[fillbg{i}]scale={max(2,w//4)}:{max(2,h//4)}:"
                        f"force_original_aspect_ratio=increase,"
                        f"crop={max(2,w//4)}:{max(2,h//4)},gblur=sigma=12,"
                        f"scale={w}:{h},"
                        f"eq=brightness=-0.08:saturation=1.1[fillbgb{i}];"
                        f"[fillfg{i}]scale={w}:{h}:"
                        f"force_original_aspect_ratio=decrease[fillfgs{i}];"
                        f"[fillbgb{i}][fillfgs{i}]"
                        f"overlay=(W-w)/2:(H-h)/2:shortest=1,setsar=1,fps={fps},settb=AVTB"
                        f"{post_chain}[{label}]")

            # A full-length background preserves leading, internal and trailing gaps.
            filter_parts.append(
                f"color=c=black:s={output_settings['width']}x{output_settings['height']}:"
                f"r={output_settings.get('fps', 30)}:d={total_duration}[bg]"
            )
            current_bg = "bg"

            # 6. Overlay clips onto background (with xfade if defined for base track)
            track_0_clips = [c for c in sorted_video_clips if getattr(c, "track_index", 0) == 0]
            has_xfade = False
            track_0_transitions = []
            if len(track_0_clips) >= 2:
                for c in track_0_clips[:-1]:
                    t = c.properties.get("transition")
                    track_0_transitions.append(t)
                    if t and (
                        (isinstance(t, str) and t.lower() != "none") or
                        (isinstance(t, dict) and t.get("type", t.get("transition_type", "none")).lower() != "none") or
                        (hasattr(t, "type") and str(getattr(t, "type", "none")).lower() != "none") or
                        (hasattr(t, "transition_type") and str(getattr(t, "transition_type", "none")).lower() != "none")
                    ):
                        has_xfade = True

            if has_xfade:
                xfade_labels = [f"[v{sorted_video_clips.index(c)}_prep]" for c in track_0_clips]
                xfade_segment = apply_xfade_transitions(
                    xfade_labels, track_0_transitions,
                    durations=[c.timeline_duration for c in track_0_clips])
                if xfade_segment:
                    filter_parts.append(xfade_segment)
                    last_xfade_label = f"v0{len(track_0_transitions)}"
                    next_bg = "bg_xfade"
                    filter_parts.append(f"[{current_bg}][{last_xfade_label}]overlay=eof_action=pass:repeatlast=0[{next_bg}]")
                    current_bg = next_bg

                # Overlay any clips on other tracks (V2, V3, etc.)
                overlay_clips = [c for c in sorted_video_clips if getattr(c, "track_index", 0) != 0]
                for i, clip in enumerate(overlay_clips):
                    idx = sorted_video_clips.index(clip)
                    label = f"v{idx}_prep"
                    start = clip.timeline_start
                    end = clip.timeline_end

                    next_bg = f"bg_ov_{i}"
                    props = clip.properties
                    blend_mode = str(props.get("blend_mode") or "normal").lower()

                    pos_x = props.get("pos_x", props.get("position_x", props.get("x", 0)))
                    pos_y = props.get("pos_y", props.get("position_y", props.get("y", 0)))
                    if props.get("pip_parent") and isinstance(pos_x, (int, float)) and isinstance(pos_y, (int, float)):
                        # PiP stores a normalised centre offset (-0.35..0.35);
                        # convert to an overlay expression in output pixels.
                        pos_params = (f"x='(W-w)/2+{float(pos_x):g}*W':"
                                      f"y='(H-h)/2+{float(pos_y):g}*H':")
                    else:
                        pos_params = f"x={pos_x}:y={pos_y}:" if (pos_x or pos_y) else ""

                    if blend_mode == "normal":
                        overlay_filter = f"[{current_bg}][{label}]overlay={pos_params}eof_action=pass:repeatlast=0:enable='gte(t,{start})*lt(t,{end})'"
                    else:
                        blend_map = {
                            "multiply": "multiply",
                            "screen": "screen",
                            "overlay": "overlay",
                            "darken": "darken",
                            "lighten": "lighten",
                            "color_burn": "colorburn",
                            "color_dodge": "colordodge",
                            "addition": "addition",
                            "difference": "difference",
                            "exclusion": "exclusion",
                            "hard_light": "hardlight",
                            "soft_light": "softlight"
                        }
                        ffmpeg_blend = blend_map.get(blend_mode, "normal")
                        if ffmpeg_blend == "normal":
                            overlay_filter = f"[{current_bg}][{label}]overlay={pos_params}eof_action=pass:repeatlast=0:enable='gte(t,{start})*lt(t,{end})'"
                        else:
                            overlay_filter = f"[{current_bg}][{label}]blend=all_mode={ffmpeg_blend}:enable='gte(t,{start})*lt(t,{end})'"

                    filter_parts.append(f"{overlay_filter}[{next_bg}]")
                    current_bg = next_bg
            else:
                for i, clip in enumerate(sorted_video_clips):
                    label = f"v{i}_prep"
                    start = clip.timeline_start
                    end = clip.timeline_end

                    next_bg = f"bg_{i}"
                    props = clip.properties
                    blend_mode = str(props.get("blend_mode") or "normal").lower()
                    pos_x = props.get("pos_x", props.get("position_x", props.get("x", 0)))
                    pos_y = props.get("pos_y", props.get("position_y", props.get("y", 0)))
                    if props.get("pip_parent") and isinstance(pos_x, (int, float)) and isinstance(pos_y, (int, float)):
                        # PiP stores a normalised centre offset (-0.35..0.35);
                        # convert to an overlay expression in output pixels.
                        pos_params = (f"x='(W-w)/2+{float(pos_x):g}*W':"
                                      f"y='(H-h)/2+{float(pos_y):g}*H':")
                    else:
                        pos_params = f"x={pos_x}:y={pos_y}:" if (pos_x or pos_y) else ""

                    if blend_mode == "normal":
                        overlay_filter = f"[{current_bg}][{label}]overlay={pos_params}eof_action=pass:repeatlast=0:enable='gte(t,{start})*lt(t,{end})'"
                    else:
                        blend_map = {
                            "multiply": "multiply",
                            "screen": "screen",
                            "overlay": "overlay",
                            "darken": "darken",
                            "lighten": "lighten",
                            "color_burn": "colorburn",
                            "color_dodge": "colordodge",
                            "addition": "addition",
                            "difference": "difference",
                            "exclusion": "exclusion",
                            "hard_light": "hardlight",
                            "soft_light": "softlight"
                        }
                        ffmpeg_blend = blend_map.get(blend_mode, "normal")

                        if ffmpeg_blend == "normal":
                            overlay_filter = f"[{current_bg}][{label}]overlay={pos_params}eof_action=pass:repeatlast=0:enable='gte(t,{start})*lt(t,{end})'"
                        else:
                            overlay_filter = f"[{current_bg}][{label}]blend=all_mode={ffmpeg_blend}:enable='gte(t,{start})*lt(t,{end})'"

                    filter_parts.append(f"{overlay_filter}[{next_bg}]")
                    current_bg = next_bg

            # --- Phase 14: Text overlay drawtext filters ---
            def _get_val(obj, key, default=None):
                if isinstance(obj, dict):
                    return obj.get(key, default)
                return getattr(obj, key, default)

            text_layers = []
            for layer in graphics_layers:
                ltype = _get_val(layer, "layer_type") or "text"
                content = _get_val(layer, "content") or _get_val(layer, "text_content") or _get_val(layer, "text")
                if ltype in ("text", "subtitle", "lower_third") and content:
                    text_layers.append(layer)

            for t_idx, layer in enumerate(text_layers):
                content = _get_val(layer, "content") or _get_val(layer, "text_content") or _get_val(layer, "text") or ""
                font_size = _get_val(layer, "font_size", 48)
                font_color = _get_val(layer, "font_color", "#FFFFFF")
                start_time = float(_get_val(layer, "start_time", 0.0) or 0.0)
                duration = float(_get_val(layer, "duration", 5.0) or 5.0)
                # Explicit end_time is the exact segment boundary the
                # producer computed; start+duration can drift by float
                # rounding and bleed one frame into the next segment.
                raw_end = _get_val(layer, "end_time")
                end_time = (float(raw_end) if raw_end is not None
                            else start_time + duration)

                # Position: model stores 0-1 normalized, convert to pixels, or absolute
                raw_x = _get_val(layer, "position_x", 0.5)
                raw_y = _get_val(layer, "position_y", 0.9)
                try:
                    pos_x = float(raw_x if raw_x is not None else 0.5)
                except (ValueError, TypeError):
                    pos_x = 0.5
                try:
                    pos_y = float(raw_y if raw_y is not None else 0.9)
                except (ValueError, TypeError):
                    pos_y = 0.9

                if 0.0 <= pos_x <= 1.0:
                    x_expr = f"(w*{pos_x})-(tw/2)"
                else:
                    x_expr = f"{pos_x}"

                if 0.0 <= pos_y <= 1.0:
                    y_expr = f"(h*{pos_y})-(th/2)"
                else:
                    y_expr = f"{pos_y}"

                # Font: resolve to absolute path or fall back to font= param
                font_family = _get_val(layer, "font_family", "Arial") or "Arial"
                font_path = self._resolve_font_path(font_family)
                if font_path:
                    font_param = f"fontfile='{self._escape_filter_path(font_path)}'"
                else:
                    # Fallback: let FFmpeg/fontconfig resolve by name
                    font_param = f"font='{self._escape_drawtext(font_family)}'"

                # Background box (optional)
                box_params = ""
                bg_color = _get_val(layer, "background_color")
                if bg_color:
                    box_params = f":box=1:boxcolor={bg_color}:boxborderw=5"

                # Opacity / alpha (optional)
                alpha_param = ""
                opacity = _get_val(layer, "opacity")
                if opacity is not None:
                    try:
                        alpha_val = float(opacity)
                        if 0.0 <= alpha_val <= 1.0:
                            alpha_param = f":alpha={alpha_val}"
                    except (ValueError, TypeError):
                        pass

                # 3D-style text: extruded shadow + border + gentle float.
                style_3d = str(_get_val(layer, "text_style", "") or "").lower() == "3d"
                shadow_params = ""
                if style_3d:
                    shadow_params = (":shadowcolor=black@0.85:shadowx=5:shadowy=5"
                                     ":borderw=2:bordercolor=black@0.6")
                    y_expr = f"({y_expr})-8*sin(t*2.5)"
                # Rulebook text animation: pop (0.2-0.3s scale+alpha)
                # or calm fade (0.5s alpha).  Times are timeline times.
                anim = _get_val(layer, "animation")
                fontsize_expr = f"{font_size}"
                if isinstance(anim, dict) and anim.get("type") in ("pop", "fade"):
                    try:
                        anim_dur = float(anim.get("duration", 0.25))
                    except (TypeError, ValueError):
                        anim_dur = 0.25
                    anim_dur = max(0.05, min(2.0, anim_dur))
                    alpha_param = (":alpha='if(lt(t," f"{start_time + anim_dur:g}"
                                   f"),(t-{start_time:g})/{anim_dur:g},1)'")
                    # NOTE: animated fontsize expressions segfault
                    # ffmpeg 6.1 drawtext (CI exit -11); pop is the
                    # alpha ramp above at the final font size.
                # Wrap + auto-fit: title kabhi frame se bahar kata na ho.
                try:
                    req_size = float(fontsize_expr)
                except (TypeError, ValueError):
                    req_size = 48.0
                lines, fitted = wrap_text_for_frame(
                    str(content), int(output_settings['width']), req_size)
                line_h = fitted * 1.22
                for li, line in enumerate(lines or [str(content)]):
                    esc_line = self._escape_drawtext(line)
                    y_line = f"({y_expr})+{(li - (len(lines) - 1) / 2) * line_h:g}"
                    drawtext = (
                        f"drawtext={font_param}"
                        f":fontsize={fitted}"
                        f":fontcolor={font_color}"
                        f":text='{esc_line}':expansion=none"
                        f":x={x_expr}:y={y_line}"
                        # [start, end): between() is inclusive at both
                        # ends, so at an exact segment boundary frame
                        # the old and new slot texts both drew.
                        f":enable='gte(t,{start_time:g})*lt(t,{end_time:g})'"
                        f"{box_params}"
                        f"{alpha_param}"
                        f"{shadow_params}"
                    )
                    next_label = f"txt_{t_idx}_{li}"
                    filter_parts.append(
                        f"[{current_bg}]{drawtext}[{next_label}]")
                    current_bg = next_label

            # Global color correction
            global_eq = []
            if "brightness" in global_color_meta:
                br = float(global_color_meta["brightness"])
                if abs(br) > 1.0:
                    br = br / 100.0
                global_eq.append(f"brightness={max(-1.0, min(1.0, br)):.4f}")
            if "contrast" in global_color_meta:
                ct = float(global_color_meta["contrast"])
                global_eq.append(f"contrast={max(0.0, min(3.0, ct)):.4f}")
            if "saturation" in global_color_meta:
                sat = float(global_color_meta["saturation"])
                if sat > 3.0 or sat < 0.0:
                    sat = 1.0 + (sat / 100.0)
                global_eq.append(f"saturation={max(0.0, min(3.0, sat)):.4f}")

            global_filters: List[str] = []
            if global_eq:
                global_filters.append(f"eq={':'.join(global_eq)}")

            g_temperature = str(global_color_meta.get("temperature", "")).lower()
            if g_temperature == "warm":
                global_filters.append("colortemperature=temperature=4500")
            elif g_temperature == "cold":
                global_filters.append("colortemperature=temperature=7500")

            cw = global_color_meta.get("color_wheels")
            if isinstance(cw, dict):
                def _clamp_wheel(d: Any, ch: str) -> float:
                    if not isinstance(d, dict):
                        return 0.0
                    return max(-1.0, min(1.0, float(d.get(ch, 0.0) or 0.0)))

                lift = cw.get("lift") or {}
                gamma = cw.get("gamma") or {}
                gain = cw.get("gain") or {}
                wheel_vals = (
                    _clamp_wheel(lift, "r"), _clamp_wheel(lift, "g"), _clamp_wheel(lift, "b"),
                    _clamp_wheel(gamma, "r"), _clamp_wheel(gamma, "g"), _clamp_wheel(gamma, "b"),
                    _clamp_wheel(gain, "r"), _clamp_wheel(gain, "g"), _clamp_wheel(gain, "b"),
                )
                if any(abs(v) > 1e-4 for v in wheel_vals):
                    global_filters.append(
                        "colorbalance="
                        f"rs={wheel_vals[0]:.3f}:gs={wheel_vals[1]:.3f}:bs={wheel_vals[2]:.3f}"
                        f":rm={wheel_vals[3]:.3f}:gm={wheel_vals[4]:.3f}:bm={wheel_vals[5]:.3f}"
                        f":rh={wheel_vals[6]:.3f}:gh={wheel_vals[7]:.3f}:bh={wheel_vals[8]:.3f}"
                    )

            lut_file = global_color_meta.get("lut_path", global_color_meta.get("lut"))
            if lut_file and os.path.isfile(str(lut_file)):
                lut_escaped = self._escape_filter_path(lut_file)
                global_filters.append(f"lut3d=file='{lut_escaped}'")

            if global_filters:
                filter_parts.append(f"[{current_bg}]{','.join(global_filters)}[video_out]")
            else:
                filter_parts.append(f"[{current_bg}]copy[video_out]")

        # Process audio tracks
        audio_input_offset = len(video_clips)
        primary_clips = []
        secondary_clips = []
        sfx_clips = []
        for i, clip in enumerate(audio_clips):
            role = clip.properties.get("role", "primary")
            if role in ("background_music", "music", "secondary"):
                secondary_clips.append((i, clip))
            elif role == "sfx":
                # Synthesized SFX: mixed after ducking so it neither
                # ducks the music nor gets ducked by the voice.
                sfx_clips.append((i, clip))
            else:
                primary_clips.append((i, clip))

        def build_audio_stream(clips, stream_name):
            if not clips:
                return False
            labels = []
            for idx, c in clips:
                input_idx = audio_input_offset + idx
                lbl = f"a{idx}"
                delay_ms = max(0, int(c.timeline_start * 1000))
                tempo = _effective_speed(c.properties, c.source_duration,
                                         c.timeline_duration)
                tempo_filters = []
                while tempo > 2:
                    tempo_filters.append("atempo=2")
                    tempo /= 2
                while tempo < 0.5:
                    tempo_filters.append("atempo=0.5")
                    tempo *= 2
                tempo_filters.append(f"atempo={tempo}")
                # Mixer chain: clip volume x track volume x master volume;
                # muted at clip/track/master level or solo-excluded = silent.
                def _gain(key, default=1.0):
                    try:
                        value = float(c.properties.get(key, default))
                    except (TypeError, ValueError):
                        raise ValueError(f"Clip {c.clip_id} has invalid {key}")
                    if not math.isfinite(value) or value < 0:
                        raise ValueError(f"Clip {c.clip_id} has invalid {key}")
                    return value
                muted = bool(c.properties.get("muted") or c.properties.get("track_muted")
                             or c.properties.get("track_solo_excluded"))
                volume = 0.0 if muted else _gain("volume") * _gain("track_volume") * master_volume
                extra_filters = []
                eq = c.properties.get("eq")
                if isinstance(eq, dict):
                    for freq, width, key in ((100, 200, "bass"), (1000, 500, "mid"), (8000, 3000, "treble")):
                        try:
                            gain_db = float(eq.get(key, 0) or 0)
                        except (TypeError, ValueError):
                            raise ValueError(f"Clip {c.clip_id} has invalid eq.{key}")
                        if abs(gain_db) > 0.01:
                            gain_db = max(-20.0, min(20.0, gain_db))
                            extra_filters.append(f"equalizer=f={freq}:t=o:w={width}:g={gain_db:.1f}")
                try:
                    fade_in = float(c.properties.get("fade_in", 0) or 0)
                    fade_out = float(c.properties.get("fade_out", 0) or 0)
                except (TypeError, ValueError):
                    raise ValueError(f"Clip {c.clip_id} has invalid fade")
                if fade_in > 0:
                    extra_filters.append(f"afade=t=in:st=0:d={fade_in:g}")
                if fade_out > 0:
                    extra_filters.append(
                        f"afade=t=out:st={max(0.0, c.timeline_duration - fade_out):g}:d={fade_out:g}")
                extra = ("," + ",".join(extra_filters)) if extra_filters else ""
                # Rulebook volume envelope (music duck/swell/drop):
                # piecewise gain over clip-local time, eval per frame.
                envelope = c.properties.get("volume_envelope")
                volume_filter = f"volume={volume:g}"
                if isinstance(envelope, list) and envelope:
                    pts = []
                    for pt in envelope:
                        if isinstance(pt, dict):
                            try:
                                pts.append((float(pt["time"]), float(pt["gain"])))
                            except (KeyError, TypeError, ValueError):
                                raise ValueError(
                                    f"Clip {c.clip_id} has invalid volume_envelope")
                    if pts and all(math.isfinite(a) and math.isfinite(b) and b >= 0
                                   for a, b in pts):
                        pts.sort()
                        expr = f"{pts[-1][1] * volume:g}"
                        for (t0, g0), (t1, _g1) in zip(
                                reversed(pts[:-1]), reversed(pts[1:])):
                            expr = (f"if(lt(t,{t1:g}),{g0 * volume:g},{expr})")
                        volume_filter = f"volume='{expr}':eval=frame"
                audio_filter = (
                    f"[{input_idx}:a]asetpts=PTS-STARTPTS,{','.join(tempo_filters)},"
                    f"atrim=duration={c.timeline_duration},{volume_filter}{extra},"
                    f"aresample={output_settings.get('audio_sample_rate', 48000)},"
                    f"aformat=channel_layouts=stereo:sample_fmts=fltp,"
                    f"adelay={delay_ms}|{delay_ms}[{lbl}]"
                )
                # Pan (clip pan wins over track pan): constant-centre gains.
                pan_raw = c.properties.get("pan", c.properties.get("track_pan", 0))
                try:
                    pan = float(pan_raw or 0)
                except (TypeError, ValueError):
                    raise ValueError(f"Clip {c.clip_id} has invalid pan")
                if not math.isfinite(pan):
                    raise ValueError(f"Clip {c.clip_id} has invalid pan")
                pan = max(-1.0, min(1.0, pan))
                if abs(pan) > 1e-6:
                    left = 1.0 if pan <= 0 else 1.0 - pan
                    right = 1.0 if pan >= 0 else 1.0 + pan
                    audio_filter = audio_filter.replace(
                        f"adelay={delay_ms}|{delay_ms}",
                        f"pan=stereo|c0={left:g}*c0|c1={right:g}*c1,adelay={delay_ms}|{delay_ms}")
                filter_parts.append(audio_filter)
                labels.append(lbl)
            
            if len(labels) == 1:
                filter_parts.append(f"[{labels[0]}]acopy[{stream_name}]")
            else:
                amix_inputs = "".join(f"[{lbl}]" for lbl in labels)
                filter_parts.append(f"{amix_inputs}amix=inputs={len(labels)}:duration=longest:dropout_transition=0:normalize=0[{stream_name}]")
            return True

        has_primary = build_audio_stream(primary_clips, "primary_audio")
        has_secondary = build_audio_stream(secondary_clips, "secondary_audio")
        has_sfx = build_audio_stream(sfx_clips, "sfx_audio")
        # A producer volume envelope already encodes duck/swell/drop;
        # sidechain on top would double-duck the music.
        if any(c.properties.get("volume_envelope") for _i, c in secondary_clips):
            apply_ducking = False

        current_audio = None
        
        if apply_ducking and has_primary and has_secondary:
            # Sidechain compression for ducking
            filter_parts.append("[primary_audio]asplit=2[primary_out][primary_sc]")
            filter_parts.append("[secondary_audio][primary_sc]sidechaincompress=threshold=0.05:ratio=4:attack=5:release=50[secondary_ducked]")
            filter_parts.append("[primary_out][secondary_ducked]amix=inputs=2:duration=longest:dropout_transition=2:normalize=0[mixed_audio]")
            current_audio = "mixed_audio"
        elif has_primary and has_secondary:
            filter_parts.append("[primary_audio][secondary_audio]amix=inputs=2:duration=longest:dropout_transition=2:normalize=0[mixed_audio]")
            current_audio = "mixed_audio"
        elif has_primary:
            current_audio = "primary_audio"
        elif has_secondary:
            current_audio = "secondary_audio"

        if has_sfx and current_audio:
            filter_parts.append(
                f"[{current_audio}][sfx_audio]amix=inputs=2:duration=longest"
                ":dropout_transition=0:normalize=0[mixed_sfx_audio]")
            current_audio = "mixed_sfx_audio"
        elif has_sfx:
            current_audio = "sfx_audio"

        has_audio = False
        if current_audio:
            has_audio = True
            if apply_normalize:
                # EBU R128 normalization (loudnorm)
                filter_parts.append(f"[{current_audio}]loudnorm=I=-16:TP=-1.5:LRA=11,apad,atrim=duration={total_duration}[audio_out]")
            else:
                filter_parts.append(f"[{current_audio}]apad,atrim=duration={total_duration}[audio_out]")

        filter_complex = ";".join(filter_parts) if filter_parts else ""
        return filter_complex, has_video, has_audio


def create_timeline_compiler() -> TimelineCompiler:
    """Factory function."""
    return TimelineCompiler()
