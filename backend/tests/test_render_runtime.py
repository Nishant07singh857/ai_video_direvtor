"""Standalone runtime checks for timeline compilation and FFmpeg probing.

These tests intentionally do not use the application's database fixtures.  They
create all media below pytest's temporary directory and only exercise the
renderer/compiler boundary.
"""

import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest

from video_engine.rendering.ffmpeg_renderer import FFmpegRenderer
from video_engine.rendering.timeline_to_ffmpeg import ResolvedClip, TimelineCompiler


FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


def _clip(clip_id, start, end, *, track=0, order=0, kind="video"):
    return ResolvedClip(
        clip_id=clip_id,
        track_type=kind,
        source_path="source.mp4",
        source_start=0,
        source_end=1,
        source_duration=1,
        timeline_start=start,
        timeline_end=end,
        timeline_duration=end - start,
        sequence_order=order,
        track_index=track,
    )


def test_compiler_uses_layer_for_z_order_and_timeline_for_placement():
    compiler = TimelineCompiler()
    result = compiler.compile(
        {"total_duration": 3, "tracks": []},
        [
            _clip("base-a", 0, 1, order=7),
            _clip("base-b", 2, 3, order=2),
            _clip("overlay", 1, 2, track=1, order=0),
        ],
        {"width": 64, "height": 64, "fps": 10},
    )

    assert result.total_duration == pytest.approx(3)
    filters = result.ffmpeg_inputs.filter_complex
    assert "concat=" not in filters
    assert "setpts=PTS-STARTPTS+2/TB" in filters
    assert "overlay=eof_action=pass:repeatlast=0" in filters


@pytest.mark.skipif(not FFMPEG or not FFPROBE, reason="ffmpeg and ffprobe are required")
def test_renderer_reports_media_duration_not_wall_clock(tmp_path: Path):
    source = tmp_path / "source.mp4"
    output = tmp_path / "render.mp4"
    subprocess.run(
        [
            FFMPEG, "-y", "-f", "lavfi", "-i", "color=c=red:s=64x64:r=10",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=8000",
            "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-shortest", str(source),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    compiler = TimelineCompiler()
    compiled = compiler.compile(
        {"total_duration": 1.5, "tracks": []},
        [
            ResolvedClip("v", "video", str(source), 0, 1, 1, 0, 1.5, 1.5, 0),
            ResolvedClip("a", "audio", str(source), 0, 1, 1, 0, 1.5, 1.5, 0),
        ],
        {"width": 64, "height": 64, "fps": 10, "video_codec": "libx264", "crf": 35,
         "preset": "ultrafast", "audio_codec": "aac", "audio_bitrate": "32k"},
    )
    result = asyncio.run(FFmpegRenderer(FFMPEG, FFPROBE, timeout=60).render(
        inputs=compiled.ffmpeg_inputs.inputs,
        input_options=compiled.ffmpeg_inputs.input_options,
        filter_complex=compiled.ffmpeg_inputs.filter_complex,
        output_mapping=compiled.ffmpeg_inputs.output_mapping,
        output_options=compiled.ffmpeg_inputs.output_options,
        output_path=str(output),
        total_duration=compiled.total_duration,
    ))
    assert result.success, result.error_message
    assert result.duration == pytest.approx(1.5, abs=0.15)
    assert result.duration != pytest.approx(0, abs=0.01)
    assert result.audio_codec


# --- Regression: "Separator is not found, and chunk exceed the limit" ---
# Live 44-clip/431s/1080p export died after ~6 min: FFmpeg stderr status
# updates are CR-separated (no newline), so readline()'s 64 KiB default
# limit tripped and progress looked frozen.  These tests drive a real
# subprocess emitting a >64 KiB single line plus >64 KiB of CR-separated
# progress with no newline through the renderer's stream reader.

def test_iter_stream_lines_survives_huge_line_and_cr_progress():
    import sys

    from video_engine.rendering.ffmpeg_renderer import (
        _iter_stream_lines,
        _parse_progress,
    )

    script = (
        "import sys\n"
        # One 200 KiB line (huge filtergraph echo), newline-terminated.
        "sys.stderr.write('x' * 200000 + '\\n')\n"
        # 3000 CR-separated status updates, NO newline: >64 KiB total,
        # exactly what FFmpeg emits while encoding.
        "for i in range(3000):\n"
        "    sys.stderr.write(f'frame={i} time=00:00:{i % 60:02d}.00\\r')\n"
        "sys.stderr.write('frame=9999 time=00:07:11.00\\n')\n"
        "sys.stderr.flush()\n"
    )

    async def collect():
        # Deliberately NO large limit= : the chunked reader alone must
        # survive the default 64 KiB StreamReader limit.
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-c", script,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        lines = [line async for line in _iter_stream_lines(proc.stderr)]
        await proc.wait()
        assert proc.returncode == 0
        return lines

    lines = asyncio.run(collect())
    assert len(lines[0]) == 200000
    progress = [line for line in lines if line.startswith(b"frame=")]
    assert len(progress) == 3001
    # Progress is parsed incrementally (not frozen until a newline).
    frame, elapsed = asyncio.run(_parse_progress(progress[-1].decode()))
    assert frame == 9999
    assert elapsed == pytest.approx(431.0)


def test_run_ffmpeg_survives_huge_stderr_and_bounds_tail(tmp_path: Path):
    import sys

    from video_engine.rendering.ffmpeg_renderer import run_ffmpeg

    output = tmp_path / "out.mp4"
    script = (
        "import sys\n"
        "sys.stderr.write('y' * 300000 + '\\n')\n"
        "for i in range(3000):\n"
        "    sys.stderr.write(f'frame={i} time=00:01:00.00\\r')\n"
        "sys.stdout.write('z' * 300000 + '\\n')\n"  # stdout must be drained
        f"open({str(output)!r}, 'wb').write(b'x' * 1024)\n"
    )
    result = asyncio.run(run_ffmpeg(
        [sys.executable, "-c", script, str(output)], total_duration=431.0,
    ))
    assert result.success, result.error_message
    assert result.file_size == 1024
    # Retained stderr tail is bounded per line, whatever was printed.
    assert result.stderr
    assert all(len(line) <= 2100 for line in result.stderr.splitlines())


def test_long_render_caps_slow_software_preset_at_veryfast():
    def preset_for(duration, preset):
        clip = ResolvedClip(
            "v", "video", "source.mp4", 0, duration, duration,
            0, duration, duration, 0,
        )
        result = TimelineCompiler().compile(
            {"total_duration": duration, "tracks": []}, [clip],
            {"width": 1920, "height": 1080, "fps": 30, "preset": preset},
        )
        opts = result.ffmpeg_inputs.output_options
        return opts[opts.index("-preset") + 1]

    # >180s: medium/slow capped (431s live export decision).
    assert preset_for(431, "medium") == "veryfast"
    assert preset_for(431, "slow") == "veryfast"
    # Short renders and explicit fast presets are untouched.
    assert preset_for(60, "medium") == "medium"
    assert preset_for(431, "ultrafast") == "ultrafast"
    assert preset_for(431, "fast") == "fast"


@pytest.mark.skipif(not FFMPEG or not FFPROBE, reason="ffmpeg and ffprobe are required")
def test_progress_callback_failure_does_not_kill_render(tmp_path: Path):
    source = tmp_path / "source.mp4"
    output = tmp_path / "render.mp4"
    subprocess.run(
        [
            FFMPEG, "-y", "-f", "lavfi", "-i", "color=c=blue:s=64x64:r=10",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=8000",
            "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-shortest", str(source),
        ],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    compiled = TimelineCompiler().compile(
        {"total_duration": 1, "tracks": []},
        [
            ResolvedClip("v", "video", str(source), 0, 1, 1, 0, 1, 1, 0),
            ResolvedClip("a", "audio", str(source), 0, 1, 1, 0, 1, 1, 0),
        ],
        {"width": 64, "height": 64, "fps": 10, "video_codec": "libx264",
         "crf": 35, "preset": "ultrafast", "audio_codec": "aac",
         "audio_bitrate": "32k"},
    )

    def exploding_callback(_progress):
        raise RuntimeError("progress consumer exploded")

    result = asyncio.run(FFmpegRenderer(FFMPEG, FFPROBE, timeout=60).render(
        inputs=compiled.ffmpeg_inputs.inputs,
        input_options=compiled.ffmpeg_inputs.input_options,
        filter_complex=compiled.ffmpeg_inputs.filter_complex,
        output_mapping=compiled.ffmpeg_inputs.output_mapping,
        output_options=compiled.ffmpeg_inputs.output_options,
        output_path=str(output),
        total_duration=compiled.total_duration,
        progress_callback=exploding_callback,
    ))
    assert result.success, result.error_message
