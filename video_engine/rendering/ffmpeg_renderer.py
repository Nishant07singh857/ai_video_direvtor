"""
FFmpeg Renderer.
Executes FFmpeg commands safely with progress tracking and error handling.
"""

import asyncio
import subprocess
import tempfile
import os
import shutil
import signal
import time
import collections
import inspect
import json
import math
import re
from fractions import Fraction
from typing import List, Optional, Dict, Any, Callable
from dataclasses import dataclass
from pathlib import Path


# Parse FFmpeg progress from stderr
_FRAME_RE = re.compile(r"frame=\s*(\d+)")
_TIME_RE = re.compile(r"time=(\d+):(\d+):([\d.]+)")

# Live failure (44-clip, 431s, 1080p export): render died after ~6 min with
# "Separator is not found, and chunk exceed the limit".  FFmpeg writes its
# status/progress updates to stderr separated by "\r" (carriage return), not
# "\n", so asyncio's StreamReader.readline() (default 64 KiB limit) kept
# buffering status updates -- plus the huge multi-input filtergraph echo --
# until the limit tripped and killed the whole render; progress also looked
# frozen (0, then a jump) because no "\n" ever arrived to flush a line.
# Defence in depth:
#   * spawn with a large stream limit (16 MiB), and
#   * never use readline(): read raw chunks and split on "\r" AND "\n"
#     ourselves (_iter_stream_lines), so no line length can raise
#     LimitOverrunError and progress is parsed as it is emitted, and
#   * bound what we retain per line / in the stderr tail, and
#   * guard every per-line parse/callback so progress handling can never
#     kill (or stall, by stopping draining) the render.
_STREAM_LIMIT_BYTES = 16 * 1024 * 1024
_READ_CHUNK_BYTES = 64 * 1024
# A single logical line longer than this is emitted in bounded pieces
# (progress tokens in the tail still get parsed) instead of being buffered
# whole; normal FFmpeg lines are far below this.
_MAX_LINE_BYTES = 1024 * 1024
# Retained stderr tail: bounded lines x bounded chars, whatever FFmpeg prints.
_MAX_STORED_LINE_CHARS = 2000


async def _iter_stream_lines(stream, *, max_line_bytes: int = _MAX_LINE_BYTES):
    """Yield lines from an asyncio stream, splitting on CR and LF.

    Chunked reads only -- unlike ``StreamReader.readline()`` this can never
    raise ``LimitOverrunError`` ("Separator is not found, and chunk exceed
    the limit") no matter how long a line is or how many CR-separated
    FFmpeg status updates arrive without a newline.  Memory stays bounded:
    an over-long line is yielded in ``max_line_bytes`` pieces.
    """
    buffer = bytearray()
    while True:
        chunk = await stream.read(_READ_CHUNK_BYTES)
        if not chunk:
            break
        buffer.extend(chunk)
        while True:
            idx_n = buffer.find(b"\n")
            idx_r = buffer.find(b"\r")
            candidates = [i for i in (idx_n, idx_r) if i != -1]
            if not candidates:
                break
            idx = min(candidates)
            line = bytes(buffer[:idx])
            del buffer[: idx + 1]
            # Emit an over-long line in bounded pieces rather than whole.
            while len(line) > max_line_bytes:
                yield line[:max_line_bytes]
                line = line[max_line_bytes:]
            yield line
        while len(buffer) > max_line_bytes:
            yield bytes(buffer[:max_line_bytes])
            del buffer[:max_line_bytes]
    if buffer:
        yield bytes(buffer)


def _bounded_line(text: str, limit: int = _MAX_STORED_LINE_CHARS) -> str:
    """Truncate a retained log line, keeping head and tail for diagnosis."""
    if len(text) <= limit:
        return text
    keep = max(0, (limit - 40) // 2)
    return f"{text[:keep]}...[truncated {len(text)} chars]...{text[-keep:]}"


async def _parse_progress(line: str) -> tuple[int | None, float | None]:
    """Parse frame and elapsed time in seconds from an FFmpeg stderr line."""
    frame = None
    t = None
    m_f = _FRAME_RE.search(line)
    if m_f:
        frame = int(m_f.group(1))
    m_t = _TIME_RE.search(line)
    if m_t:
        h, m, s = int(m_t.group(1)), int(m_t.group(2)), float(m_t.group(3))
        t = h * 3600 + m * 60 + s
    return frame, t


@dataclass
class RenderProgress:
    """Progress information during rendering."""
    frame: int = 0
    fps: float = 0.0
    bitrate: str = ""
    total_size: str = ""
    out_time: float = 0.0
    dup_frames: int = 0
    drop_frames: int = 0
    speed: str = ""
    progress_percent: float = 0.0


@dataclass
class RenderResult:
    """Result of a render operation."""
    success: bool
    output_path: str
    duration: float
    file_size: int
    width: Optional[int] = None
    height: Optional[int] = None
    fps: Optional[float] = None
    video_codec: Optional[str] = None
    audio_codec: Optional[str] = None
    bitrate: Optional[int] = None
    error_message: Optional[str] = None
    ffmpeg_cmd: Optional[str] = None
    stderr: Optional[str] = None


class FFmpegRenderer:
    """Safe FFmpeg command execution with progress tracking."""

    def __init__(
        self,
        ffmpeg_path: str = "ffmpeg",
        ffprobe_path: str = "ffprobe",
        timeout: int = 3600,
    ):
        self.ffmpeg_path = ffmpeg_path
        self.ffprobe_path = ffprobe_path
        self.timeout = timeout
        self._process: Optional[asyncio.subprocess.Process] = None
        self._cancelled = False

    def cancel(self):
        """Cancel the current render."""
        self._cancelled = True
        if self._process and self._process.returncode is None:
            try:
                # Send SIGTERM (graceful) then SIGKILL if needed
                self._process.terminate()
            except Exception:
                pass

    def _parse_progress_line(self, line: str, total_duration: float) -> Optional[RenderProgress]:
        """Parse FFmpeg progress output line."""
        # FFmpeg progress format: key=value lines
        if "=" not in line:
            return None

        parts = line.strip().split("=")
        if len(parts) != 2:
            return None

        key, value = parts
        progress = RenderProgress()

        try:
            if key == "frame":
                progress.frame = int(value)
            elif key == "fps":
                progress.fps = float(value)
            elif key == "bitrate":
                progress.bitrate = value
            elif key == "total_size":
                progress.total_size = value
            elif key in {"out_time_us", "out_time_ms"}:
                progress.out_time = float(value) / 1_000_000
                if total_duration > 0:
                    progress.progress_percent = min(100.0, (progress.out_time / total_duration) * 100)
            elif key == "out_time":
                # Alternative format
                h, m, s = value.split(":")
                progress.out_time = int(h) * 3600 + int(m) * 60 + float(s)
                if total_duration > 0:
                    progress.progress_percent = min(100.0, (progress.out_time / total_duration) * 100)
            elif key == "dup_frames":
                progress.dup_frames = int(value)
            elif key == "drop_frames":
                progress.drop_frames = int(value)
            elif key == "speed":
                progress.speed = value
            elif key == "progress":
                if value == "end":
                    progress.progress_percent = 100.0
        except ValueError:
            pass

        # Non-time lines carry zeros, not a new progress estimate.
        if key not in {"out_time_us", "out_time_ms", "out_time", "progress"}:
            return None
        if not math.isfinite(progress.progress_percent):
            return None
        progress.progress_percent = max(0.0, progress.progress_percent)
        return progress

    async def render(
        self,
        inputs: List[str],
        input_options: List[List[str]],
        filter_complex: str,
        output_mapping: List[str],
        output_options: List[str],
        output_path: str,
        total_duration: float,
        progress_callback: Optional[Callable[[RenderProgress], None]] = None,
        db: Optional[Any] = None,
        job_id: Optional[Any] = None,
        render_job: Optional[Any] = None,
    ) -> RenderResult:
        """
        Execute FFmpeg render.

        Args:
            inputs: List of input file paths
            input_options: Per-input options
            filter_complex: FFmpeg filter_complex string
            output_mapping: -map arguments
            output_options: Output encoding options
            output_path: Output file path
            total_duration: Expected total duration for progress calculation
            progress_callback: Optional callback for progress updates
            db: Optional database session to persist progress
            job_id: Optional RenderJob UUID
            render_job: Optional RenderJob model instance

        Returns:
            RenderResult with success status and output info
        """
        if self._process is not None:
            raise RuntimeError("Renderer is already in use")
        # Cancellation belongs to one render invocation, not the renderer
        # instance.  cancel() is meaningful only while this process is live.
        self._cancelled = False
        if len(inputs) != len(input_options):
            raise ValueError("Each input must have its own options")
        if not math.isfinite(total_duration) or total_duration <= 0:
            raise ValueError("Expected duration must be finite and positive")
        if self._cancelled:
            return RenderResult(False, output_path, 0, 0, error_message="Render cancelled by user")

        # Ensure output directory exists
        await asyncio.to_thread(Path(output_path).parent.mkdir, parents=True, exist_ok=True)

        # Build command
        cmd = [self.ffmpeg_path, "-y", "-nostdin", "-filter_complex_threads", "1"]

        # Add inputs with options
        for i, (input_file, opts) in enumerate(zip(inputs, input_options)):
            cmd.extend(opts)
            cmd.extend(["-i", input_file])

        # Add filter complex
        if filter_complex:
            cmd.extend(["-filter_complex", filter_complex])

        # Add output mapping
        cmd.extend(output_mapping)

        # Add output options
        cmd.extend(output_options)

        # Add progress output (omit -nostats so standard progress is written to stderr)
        cmd.extend(["-progress", "pipe:1"])

        # Add output file
        cmd.append(output_path)

        ffmpeg_cmd_str = " ".join(cmd)
        print(f"FFmpeg command: {ffmpeg_cmd_str}")

        # Execute
        start_time = time.time()
        stderr_lines = collections.deque(maxlen=100)
        last_db_update = 0.0

        async def _update_db_progress(frame_val: Optional[int], elapsed_val: float):
            nonlocal last_db_update
            now = time.time()
            if now - last_db_update >= 2.0:
                last_db_update = now
                progress = min(elapsed_val / total_duration, 0.99)
                progress_pct = int(progress * 100)
                if db is not None:
                    try:
                        if job_id is not None:
                            from sqlalchemy import update
                            from app.models import RenderJob
                            await db.execute(
                                update(RenderJob).where(RenderJob.id == job_id).values(progress=progress_pct)
                            )
                            await db.commit()
                        elif render_job is not None:
                            render_job.progress = progress_pct
                            await db.commit()
                    except Exception:
                        pass
                elif job_id is not None:
                    try:
                        from app.core.database import async_session_maker
                        from sqlalchemy import update
                        from app.models import RenderJob
                        async with async_session_maker() as session:
                            await session.execute(
                                update(RenderJob).where(RenderJob.id == job_id).values(progress=progress_pct)
                            )
                            await session.commit()
                    except Exception:
                        pass

                if progress_callback:
                    prog = RenderProgress(
                        frame=frame_val or 0,
                        out_time=elapsed_val,
                        progress_percent=progress * 100,
                    )
                    callback_result = progress_callback(prog)
                    if inspect.isawaitable(callback_result):
                        await callback_result

        try:
            self._process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=_STREAM_LIMIT_BYTES,
            )
            if self._cancelled:
                self.cancel()

            async def read_stdout():
                if not self._process.stdout:
                    return
                async for line in _iter_stream_lines(self._process.stdout):
                    if self._cancelled:
                        try:
                            self._process.terminate()
                        except ProcessLookupError:
                            pass
                        break
                    line_str = line.decode('utf-8', errors='replace').strip()
                    if not line_str:
                        continue
                    # Progress parsing/callback must never kill the render
                    # or stop draining the pipe (that would stall FFmpeg).
                    try:
                        prog = self._parse_progress_line(line_str, total_duration)
                        if prog and progress_callback:
                            callback_result = progress_callback(prog)
                            if inspect.isawaitable(callback_result):
                                await callback_result
                    except Exception:
                        continue

            async def read_stderr():
                if not self._process.stderr:
                    return
                async for line in _iter_stream_lines(self._process.stderr):
                    line_str = line.decode('utf-8', errors='replace').strip()
                    if not line_str:
                        continue
                    stderr_lines.append(_bounded_line(line_str))
                    try:
                        frame, elapsed = await _parse_progress(line_str)
                        if elapsed is not None and total_duration > 0:
                            await _update_db_progress(frame, elapsed)
                    except Exception:
                        continue

            # Concurrently read stdout (for progress) and stderr (for errors/logs)
            # Wait for completion with timeout
            try:
                _, _, return_code = await asyncio.wait_for(
                    asyncio.gather(read_stdout(), read_stderr(), self._process.wait()),
                    timeout=self.timeout
                )
            except asyncio.TimeoutError:
                try:
                    self._process.kill()
                except ProcessLookupError:
                    pass
                await self._process.wait()
                return RenderResult(
                    success=False,
                    output_path=output_path,
                    duration=0,
                    file_size=0,
                    error_message=f"Render timed out after {self.timeout}s",
                    ffmpeg_cmd=ffmpeg_cmd_str,
                )

            if self._cancelled:
                return RenderResult(
                    success=False,
                    output_path=output_path,
                    duration=0,
                    file_size=0,
                    error_message="Render cancelled by user",
                    ffmpeg_cmd=ffmpeg_cmd_str,
                )

            elapsed = time.time() - start_time

            if return_code != 0:
                error_msg = "\n".join(list(stderr_lines)[-20:]) if stderr_lines else "FFmpeg failed"
                return RenderResult(
                    success=False,
                    output_path=output_path,
                    duration=0,
                    file_size=0,
                    error_message=f"FFmpeg exited with code {return_code}: {error_msg}",
                    ffmpeg_cmd=ffmpeg_cmd_str,
                    stderr="\n".join(stderr_lines),
                )

            # Validate output
            if not await asyncio.to_thread(os.path.exists, output_path):
                return RenderResult(
                    success=False,
                    output_path=output_path,
                    duration=0,
                    file_size=0,
                    error_message="Output file was not created",
                    ffmpeg_cmd=ffmpeg_cmd_str,
                    stderr="\n".join(stderr_lines),
                )

            file_size = await asyncio.to_thread(os.path.getsize, output_path)
            if file_size == 0:
                return RenderResult(
                    success=False,
                    output_path=output_path,
                    duration=0,
                    file_size=0,
                    error_message="Output file is empty",
                    ffmpeg_cmd=ffmpeg_cmd_str,
                    stderr="\n".join(stderr_lines),
                )

            # Probe output for metadata
            metadata = await self._probe_output(output_path)
            duration = metadata.get("duration", 0)
            format_name = str(metadata.get("format_name") or "")
            extension = Path(output_path).suffix.lower()
            expected_container = extension == ".mp4" and "mp4" in format_name.split(",")
            if (not metadata.get("width") or not metadata.get("height")
                    or not metadata.get("video_codec") or not metadata.get("fps")
                    or not metadata.get("has_video") or (not expected_container and extension == ".mp4")
                    or not math.isfinite(duration) or duration <= 0
                    or not math.isfinite(float(metadata.get("video_duration") or duration))
                    or float(metadata.get("video_duration") or duration) <= 0):
                return RenderResult(
                    success=False,
                    output_path=output_path,
                    duration=0,
                    file_size=file_size,
                    error_message="FFprobe could not verify an MP4 video stream and positive duration",
                    ffmpeg_cmd=ffmpeg_cmd_str,
                    stderr="\n".join(stderr_lines),
                )

            tolerance = max(0.1, 2 / metadata["fps"])
            if abs(duration - total_duration) > tolerance:
                return RenderResult(
                    False, output_path, duration, file_size,
                    error_message=f"Output duration {duration:.3f}s differs from timeline {total_duration:.3f}s",
                    ffmpeg_cmd=ffmpeg_cmd_str,
                )

            return RenderResult(
                success=True,
                output_path=output_path,
                duration=duration,
                file_size=file_size,
                width=metadata.get("width"),
                height=metadata.get("height"),
                fps=metadata.get("fps"),
                video_codec=metadata.get("video_codec"),
                audio_codec=metadata.get("audio_codec"),
                bitrate=metadata.get("bitrate"),
                ffmpeg_cmd=ffmpeg_cmd_str,
                stderr="\n".join(stderr_lines),
            )

        except Exception as e:
            return RenderResult(
                success=False,
                output_path=output_path,
                duration=0,
                file_size=0,
                error_message=f"Render failed: {str(e)}",
                ffmpeg_cmd=ffmpeg_cmd_str,
            )
        finally:
            if self._process and self._process.returncode is None:
                try:
                    self._process.kill()
                except ProcessLookupError:
                    pass
                await self._process.wait()
            self._process = None

    async def _probe_output(self, file_path: str) -> Dict[str, Any]:
        """Run ffprobe on output file to get metadata."""
        cmd = [
            self.ffprobe_path,
            "-v", "error",
            "-show_streams", "-show_format",
            "-of", "json",
            file_path,
        ]

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=_STREAM_LIMIT_BYTES,
            )
            try:
                stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=30.0)
            except asyncio.TimeoutError:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
                raise
            if proc.returncode == 0:
                data = json.loads(stdout.decode('utf-8'))
                streams = data.get("streams", [])
                stream = next((s for s in streams if s.get("codec_type") == "video"
                               and not s.get("disposition", {}).get("attached_pic")), {})
                audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
                fmt = data.get("format", {})

                def positive(value):
                    try:
                        number = float(value)
                        return number if math.isfinite(number) and number > 0 else None
                    except (ValueError, TypeError):
                        return None

                fps = None
                for rate in (stream.get("avg_frame_rate"), stream.get("r_frame_rate")):
                    try:
                        fps = positive(float(Fraction(rate)))
                    except (ValueError, TypeError, ZeroDivisionError):
                        continue
                    if fps:
                        break
                # An explicitly invalid container duration must not be hidden by a fallback.
                duration = positive(fmt.get("duration", stream.get("duration", audio.get("duration"))))
                bitrate = positive(fmt.get("bit_rate", stream.get("bit_rate")))
                return {
                    "width": positive(stream.get("width")),
                    "height": positive(stream.get("height")),
                    "fps": fps,
                    "duration": duration or 0,
                    "video_codec": stream.get("codec_name"),
                    "audio_codec": audio.get("codec_name"),
                    "video_duration": positive(stream.get("duration")),
                    "format_name": fmt.get("format_name"),
                    "has_video": bool(stream),
                    "bitrate": int(bitrate) if bitrate else None,
                }
        except Exception:
            pass

        return {}


def create_ffmpeg_renderer(
    ffmpeg_path: str = "ffmpeg",
    ffprobe_path: str = "ffprobe",
    timeout: int = 3600,
) -> FFmpegRenderer:
    """Factory function."""
    return FFmpegRenderer(ffmpeg_path, ffprobe_path, timeout)


async def run_ffmpeg(
    cmd: List[str],
    total_duration: float = 0.0,
    job_id: Optional[Any] = None,
    db: Optional[Any] = None,
    render_job: Optional[Any] = None,
    timeout: int = 3600,
) -> RenderResult:
    """
    Run an arbitrary FFmpeg command, reading stderr line by line,
    parsing progress, and updating DB every 2 seconds.
    """
    last_db_update = 0.0
    stderr_lines = collections.deque(maxlen=100)

    process = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=_STREAM_LIMIT_BYTES,
    )

    async def _update_db(frame: Optional[int], elapsed: float):
        nonlocal last_db_update
        now = time.time()
        if now - last_db_update >= 2.0:
            last_db_update = now
            progress = min(elapsed / total_duration, 0.99) if total_duration > 0 else 0.0
            progress_pct = int(progress * 100)
            if db is not None:
                try:
                    if job_id is not None:
                        from sqlalchemy import update
                        from app.models import RenderJob
                        await db.execute(
                            update(RenderJob).where(RenderJob.id == job_id).values(progress=progress_pct)
                        )
                        await db.commit()
                    elif render_job is not None:
                        render_job.progress = progress_pct
                        await db.commit()
                except Exception:
                    pass
            elif job_id is not None:
                try:
                    from app.core.database import async_session_maker
                    from sqlalchemy import update
                    from app.models import RenderJob
                    async with async_session_maker() as session:
                        await session.execute(
                            update(RenderJob).where(RenderJob.id == job_id).values(progress=progress_pct)
                        )
                        await session.commit()
                except Exception:
                    pass

    async def read_stderr():
        if not process.stderr:
            return
        async for line in _iter_stream_lines(process.stderr):
            line_str = line.decode('utf-8', errors='replace').strip()
            if not line_str:
                continue
            stderr_lines.append(_bounded_line(line_str))
            try:
                frame, elapsed = await _parse_progress(line_str)
                if elapsed is not None and total_duration > 0:
                    await _update_db(frame, elapsed)
            except Exception:
                continue

    async def drain_stdout():
        # stdout is a PIPE: if nobody drains it, a chatty command fills the
        # pipe buffer and deadlocks.  Discard in bounded chunks.
        if not process.stdout:
            return
        async for _line in _iter_stream_lines(process.stdout):
            pass

    try:
        await asyncio.wait_for(
            asyncio.gather(read_stderr(), drain_stdout(), process.wait()),
            timeout=timeout,
        )
    except asyncio.TimeoutError:
        try:
            process.kill()
        except ProcessLookupError:
            pass
        await process.wait()
        return RenderResult(
            success=False,
            output_path=cmd[-1] if cmd else "",
            duration=0,
            file_size=0,
            error_message=f"FFmpeg timed out after {timeout}s",
            ffmpeg_cmd=" ".join(cmd),
            stderr="\n".join(stderr_lines),
        )

    out_file = cmd[-1] if cmd else ""
    file_size = os.path.getsize(out_file) if (process.returncode == 0 and os.path.isfile(out_file)) else 0
    ok = process.returncode == 0 and file_size > 0
    err_msg = None if ok else (
        f"FFmpeg exited with code {process.returncode}" if process.returncode != 0
        else "FFmpeg produced empty or missing output file"
    )
    return RenderResult(
        success=ok,
        output_path=out_file,
        duration=total_duration,
        file_size=file_size,
        error_message=err_msg,
        ffmpeg_cmd=" ".join(cmd),
        stderr="\n".join(stderr_lines),
    )


async def render_timeline(
    inputs: List[str],
    input_options: List[List[str]],
    filter_complex: str,
    output_mapping: List[str],
    output_options: List[str],
    output_path: str,
    total_duration: float,
    job_id: Optional[Any] = None,
    db: Optional[Any] = None,
    render_job: Optional[Any] = None,
    progress_callback: Optional[Callable[[RenderProgress], None]] = None,
    timeout: int = 3600,
    ffmpeg_path: str = "ffmpeg",
    ffprobe_path: str = "ffprobe",
) -> RenderResult:
    """Convenience function running timeline render with progress tracking."""
    renderer = FFmpegRenderer(ffmpeg_path, ffprobe_path, timeout=timeout)
    return await renderer.render(
        inputs=inputs,
        input_options=input_options,
        filter_complex=filter_complex,
        output_mapping=output_mapping,
        output_options=output_options,
        output_path=output_path,
        total_duration=total_duration,
        progress_callback=progress_callback,
        db=db,
        job_id=job_id,
        render_job=render_job,
    )
