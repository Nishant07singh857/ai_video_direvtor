import os
from abc import ABC, abstractmethod
from typing import Optional

def _transcription_enabled() -> bool:
    return os.getenv('TRANSCRIPTION_ENABLED','false').strip().lower() in ('1','true','yes','on')

def _transcription_model_size(default: str = "small") -> str:
    """Configured Whisper model size/path (TRANSCRIPTION_MODEL_SIZE).

    Default "small": live evidence 2026-12-23 showed tiny Hindi garbled
    and base Hindi in Urdu script; small/medium is the usable Hindi
    range.  A local model directory path is accepted as-is.
    """
    return os.getenv('TRANSCRIPTION_MODEL_SIZE', '').strip() or default


def _transcription_language() -> Optional[str]:
    return os.getenv('TRANSCRIPTION_LANGUAGE', '').strip() or None


def _normalize_segment_text(text: str, language: Optional[str] = None) -> str:
    """Urdu-script Hindi -> Devanagari (opt-out env), else unchanged."""
    if os.getenv('TRANSCRIPTION_NORMALIZE_HINDI_SCRIPT', 'true').strip().lower() in ('0', 'false', 'no', 'off'):
        return text
    try:
        from video_engine.audio.hindi_script import normalize_hindi_script
    except ImportError:  # standalone file load without package context
        import importlib.util
        from pathlib import Path
        path = Path(__file__).resolve().parent / "hindi_script.py"
        spec = importlib.util.spec_from_file_location("hindi_script", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        normalize_hindi_script = mod.normalize_hindi_script
    return normalize_hindi_script(text, language or _transcription_language())


def _transcription_timeout() -> float:
    try:
        return max(10.0, float(os.getenv('TRANSCRIPTION_TIMEOUT_SECONDS','600')))
    except ValueError:
        return 600.0


def _wav_waveform(path: str):
    """16kHz mono PCM WAV -> float32 numpy waveform, or None.

    Feeding faster-whisper a waveform bypasses its PyAV decode path
    (``av.open(..., metadata_errors=...)`` crashes on older PyAV --
    live failure 2026-12-27).  We already extract 16kHz mono WAV with
    FFmpeg, so stdlib ``wave`` is enough; anything else returns None
    and the caller falls back to passing the file path.
    """
    import wave

    try:
        with wave.open(path, "rb") as wav:
            if wav.getframerate() != 16000 or wav.getnchannels() != 1:
                return None
            frames = wav.readframes(wav.getnframes())
            width = wav.getsampwidth()
    except Exception:
        return None
    import numpy as np

    if width == 2:
        return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if width == 4:
        return np.frombuffer(frames, dtype=np.int32).astype(np.float32) / 2147483648.0
    if width == 1:
        return (np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    return None


from typing import Optional, List, Dict, Any
from dataclasses import dataclass
from enum import Enum as PyEnum


class SpeechRecognitionStatus(str, PyEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    UNAVAILABLE = "unavailable"


@dataclass
class TranscriptResult:
    """Result of speech recognition."""
    segments: List[Dict[str, Any]]
    language: Optional[str] = None
    duration: Optional[float] = None
    status: SpeechRecognitionStatus = SpeechRecognitionStatus.PENDING
    error_message: Optional[str] = None
    model_name: Optional[str] = None
    model_version: Optional[str] = None


class SpeechAnalyzer(ABC):
    """Abstract base class for speech recognition.
    
    Defines the interface for speech-to-text analysis.
    Different implementations can use different backends
    (Whisper local, Whisper API, Azure Speech, Google Speech, etc.)
    """
    
    @abstractmethod
    async def transcribe(
        self,
        audio_path: str,
        language: Optional[str] = None,
        **kwargs,
    ) -> TranscriptResult:
        """Transcribe audio file to text with timestamps.
        
        Args:
            audio_path: Path to audio file (or video with audio)
            language: Optional language hint (ISO 639-1 code)
            **kwargs: Additional backend-specific options
            
        Returns:
            TranscriptResult with segments containing timestamps and text
        """
        ...
    
    @property
    @abstractmethod
    def analyzer_name(self) -> str:
        """Human-readable name of the analyzer."""
        ...
    
    @property
    @abstractmethod
    def is_available(self) -> bool:
        """Whether the analyzer is available (model loaded, API key set, etc.)."""
        ...
    
    @property
    @abstractmethod
    def supported_languages(self) -> List[str]:
        """List of supported language codes (ISO 639-1)."""
        ...
    
    @property
    @abstractmethod
    def supports_timestamps(self) -> bool:
        """Whether the analyzer provides word/segment-level timestamps."""
        ...


@dataclass
class WhisperConfig:
    """Configuration for Whisper-based speech recognition."""
    model_size: str = "small"  # tiny, base, small, medium, large (Hindi: small+)
    device: str = "cpu"  # cpu, cuda
    compute_type: str = "float32"  # float32, float16, int8
    language: Optional[str] = None
    beam_size: int = 5
    best_of: int = 5
    temperature: float = 0.0
    compression_ratio_threshold: float = 2.4
    log_prob_threshold: float = -1.0
    no_speech_threshold: float = 0.6


class WhisperSpeechAnalyzer:
    """Whisper-based speech analyzer.
    
    Uses the open-source Whisper model for local transcription.
    Supports multiple model sizes and compute configurations.
    
    Status: Available if whisper package is installed.
    """
    
    def __init__(self, config: Optional[dict] = None):
        config = dict(config or {})
        config.setdefault("model_size", _transcription_model_size())
        config.setdefault("language", _transcription_language())
        self.config = WhisperConfig(**config)
        self._model = None
        self._analyzer_name = f"Whisper ({self.config.model_size})"
        self._available = self._check_availability()
    
    def _check_availability(self) -> bool:
        """Check if Whisper is available."""
        try:
            import whisper  # noqa: F401  (availability probe)
            return True
        except ImportError:
            return False
    
    @property
    def analyzer_name(self) -> str:
        return self._analyzer_name
    
    @property
    def is_available(self) -> bool:
        return self._available
    
    @property
    def supported_languages(self) -> List[str]:
        # Whisper supports 99+ languages
        return [
            "en", "zh", "de", "es", "ru", "ko", "fr", "ja", "pt", "tr",
            "pl", "ca", "nl", "ar", "sv", "it", "id", "hi", "fi", "vi",
            "he", "uk", "el", "ms", "cs", "ro", "da", "hu", "ta", "no",
            "th", "ur", "hr", "bg", "lt", "la", "mi", "ml", "cy", "sk",
            "te", "fa", "lv", "bn", "sr", "az", "sl", "kn", "et", "mk",
            "br", "eu", "is", "hy", "ne", "mn", "bs", "kk", "sq", "sw",
            "gl", "mr", "pa", "si", "km", "sn", "yo", "so", "af", "oc",
            "ka", "be", "tg", "sd", "gu", "am", "yi", "lo", "uz", "fo",
            "ht", "ps", "tk", "nn", "mt", "sa", "lb", "my", "bo", "tl",
            "mg", "as", "tt", "haw", "ln", "ha", "ba", "jw", "su"
        ]
    
    @property
    def supports_timestamps(self) -> bool:
        return True
    
    @property
    def is_available(self) -> bool:
        return self._available
    
    async def transcribe(
        self,
        audio_path: str,
        language: Optional[str] = None,
        **kwargs,
    ) -> "TranscriptResult":
        """Transcribe audio using Whisper."""
        if not self._available:
            return TranscriptResult(
                segments=[],
                status=SpeechRecognitionStatus.UNAVAILABLE,
                error_message="Whisper not installed. Install with: pip install openai-whisper",
            )
        
        try:
            import whisper  # noqa: F401  (availability probe)
        except ImportError:
            return TranscriptResult(
                segments=[],
                status=SpeechRecognitionStatus.UNAVAILABLE,
                error_message="Whisper not installed. Install with: pip install openai-whisper",
            )
        
        # Load model if not already loaded
        if self._model is None:
            try:
                self._model = whisper.load_model(
                    self.config.model_size,
                    device=self.config.device,
                    download_root=None,
                )
            except Exception as e:
                return TranscriptResult(
                    segments=[],
                    status=SpeechRecognitionStatus.FAILED,
                    error_message=f"Failed to load Whisper model: {e}",
                )
        
        try:
            # Prepare options
            options = {
                "language": language or self.config.language,
                "beam_size": kwargs.get("beam_size", self.config.beam_size),
                "best_of": kwargs.get("best_of", self.config.best_of),
                "temperature": kwargs.get("temperature", self.config.temperature),
                "compression_ratio_threshold": kwargs.get(
                    "compression_ratio_threshold", 
                    self.config.compression_ratio_threshold
                ),
                "log_prob_threshold": kwargs.get(
                    "log_prob_threshold", 
                    self.config.log_prob_threshold
                ),
                "no_speech_threshold": kwargs.get(
                    "no_speech_threshold", 
                    self.config.no_speech_threshold
                ),
                "word_timestamps": True,
            }
            
            # Run transcription in thread pool to avoid blocking
            import asyncio
            import functools
            
            
            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(
                None, 
                functools.partial(self._model.transcribe, audio_path, **options)
            )
            
            # Parse Whisper result into segments
            segments = []
            for segment in result.get("segments", []):
                segments.append({
                    "start_time": segment["start"],
                    "end_time": segment["end"],
                    "text": _normalize_segment_text(segment["text"].strip(), result.get("language")),
                    "confidence": segment.get("avg_logprob", 0.0),
                    "speaker_id": None,
                    "words": segment.get("words", []),
                })
            
            return TranscriptResult(
                segments=segments,
                language=result.get("language"),
                duration=result.get("duration"),
                status=SpeechRecognitionStatus.COMPLETED,
                model_name=f"whisper-{self.config.model_size}",
                model_version=whisper.__version__,
            )
            
        except Exception as e:
            return TranscriptResult(
                segments=[],
                status=SpeechRecognitionStatus.FAILED,
                error_message=f"Transcription failed: {e}",
            )


class WhisperAPISpeechAnalyzer:
    """OpenAI Whisper API speech analyzer.
    
    Uses the OpenAI Whisper API for transcription.
    Requires OPENAI_API_KEY environment variable.
    
    Status: Available if OPENAI_API_KEY is set.
    """
    
    def __init__(self):
        self._analyzer_name = "Whisper API (OpenAI)"
        self._available = self._check_availability()
    
    def _check_availability(self) -> bool:
        import os
        return bool(os.getenv("OPENAI_API_KEY"))
    
    @property
    def analyzer_name(self) -> str:
        return self._analyzer_name
    
    @property
    def is_available(self) -> bool:
        return self._available
    
    @property
    def supported_languages(self) -> List[str]:
        # OpenAI Whisper API supports similar languages
        return [
            "en", "zh", "de", "es", "ru", "ko", "fr", "ja", "pt", "tr",
            "pl", "ca", "nl", "ar", "sv", "it", "id", "hi", "fi", "vi",
            # ... (same as Whisper local)
        ]
    
    @property
    def supports_timestamps(self) -> bool:
        return True
    
    async def transcribe(
        self,
        audio_path: str,
        language: Optional[str] = None,
        **kwargs,
    ) -> "TranscriptResult":
        if not self._available:
            return TranscriptResult(
                segments=[],
                status=SpeechRecognitionStatus.UNAVAILABLE,
                error_message="OPENAI_API_KEY not set. Set environment variable to use Whisper API.",
            )
        
        try:
            import openai
            client = openai.AsyncOpenAI()
            
            with open(audio_path, "rb") as audio_file:
                response = await client.audio.transcriptions.create(
                    model="whisper-1",
                    file=audio_file,
                    language=language,
                    response_format="verbose_json",
                    timestamp_granularities=["segment", "word"],
                )
            
            segments = []
            for segment in response.segments:
                segments.append({
                    "start_time": segment.start,
                    "end_time": segment.end,
                    "text": segment.text.strip(),
                    "confidence": getattr(segment, "avg_logprob", 0.0),
                    "speaker_id": None,
                    "words": getattr(segment, "words", []),
                })
            
            return TranscriptResult(
                segments=segments,
                language=response.language,
                duration=response.duration,
                status=SpeechRecognitionStatus.COMPLETED,
                model_name="whisper-1 (API)",
                model_version="1.0",
            )
            
        except Exception as e:
            return TranscriptResult(
                segments=[],
                status=SpeechRecognitionStatus.FAILED,
                error_message=f"API transcription failed: {e}",
            )


class UnavailableSpeechAnalyzer:
    """Fallback analyzer when no speech recognition is available."""
    
    def __init__(self, reason: str = "No speech analyzer available"):
        self._analyzer_name = "UnavailableSpeechAnalyzer"
        self._reason = reason
    
    @property
    def analyzer_name(self) -> str:
        return self._analyzer_name
    
    @property
    def is_available(self) -> bool:
        return False
    
    @property
    def supported_languages(self) -> List[str]:
        return []
    
    @property
    def supports_timestamps(self) -> bool:
        return False
    
    async def transcribe(
        self,
        audio_path: str,
        language: Optional[str] = None,
        **kwargs,
    ) -> "TranscriptResult":
        return TranscriptResult(
            segments=[],
            status=SpeechRecognitionStatus.UNAVAILABLE,
            error_message=self._reason,
        )


class FasterWhisperSpeechAnalyzer(SpeechAnalyzer):
    """faster-whisper speech analyzer using CTranslate2."""

    def __init__(self, config: Optional[dict] = None):
        config = dict(config or {})
        config.setdefault("model_size", _transcription_model_size())
        config.setdefault("language", _transcription_language())
        self.config = WhisperConfig(**config)
        self._model = None
        self._analyzer_name = f"Faster-Whisper ({self.config.model_size})"
        self._available = self._check_availability()

    def _check_availability(self) -> bool:
        # Never implicitly download a model on an upload/request path.
        # Transcription is opt-in (TRANSCRIPTION_ENABLED=true, set in prod
        # compose with a persistent HF cache volume) or a local model path.
        if not _transcription_enabled() and not os.path.isdir(str(self.config.model_size)):
            return False
        try:
            import faster_whisper  # noqa: F401
            return True
        except ImportError:
            return False

    @property
    def analyzer_name(self) -> str:
        return self._analyzer_name

    @property
    def is_available(self) -> bool:
        return self._available

    @property
    def supported_languages(self) -> List[str]:
        return [
            "en", "zh", "de", "es", "ru", "ko", "fr", "ja", "pt", "tr",
            "pl", "ca", "nl", "ar", "sv", "it", "id", "hi", "fi", "vi",
            "he", "uk", "el", "ms", "cs", "ro", "da", "hu", "ta", "no",
            "th", "ur", "hr", "bg", "lt", "la", "mi", "ml", "cy", "sk",
            "te", "fa", "lv", "bn", "sr", "az", "sl", "kn", "et", "mk",
        ]

    @property
    def supports_timestamps(self) -> bool:
        return True

    async def transcribe(
        self,
        audio_path: str,
        language: Optional[str] = None,
        **kwargs,
    ) -> TranscriptResult:
        if not self._available:
            return TranscriptResult(
                segments=[],
                status=SpeechRecognitionStatus.UNAVAILABLE,
                error_message=("Transcription is opt-in and disabled; set "
                               "TRANSCRIPTION_ENABLED=true to enable it "
                               "(model downloads on first use)."
                               if not _transcription_enabled()
                               else "faster-whisper not installed."),
            )

        import asyncio

        def _do_transcribe():
            from faster_whisper import WhisperModel
            if self._model is None:
                self._model = WhisperModel(
                    self.config.model_size,
                    device=self.config.device,
                    compute_type="int8" if self.config.device == "cpu" else "float16",
                )
            waveform = _wav_waveform(audio_path)
            segments_iter, info = self._model.transcribe(
                waveform if waveform is not None else audio_path,
                language=language or self.config.language,
                beam_size=kwargs.get("beam_size", self.config.beam_size),
                word_timestamps=True,
            )
            segments = []
            for seg in segments_iter:
                words = [
                    {"word": w.word, "start": w.start, "end": w.end}
                    for w in (seg.words or [])
                ]
                segments.append({
                    "start_time": seg.start,
                    "end_time": seg.end,
                    "text": _normalize_segment_text(seg.text.strip(), info.language),
                    "confidence": getattr(seg, "avg_logprob", 0.0),
                    "speaker_id": None,
                    "words": words,
                })
            return segments, info.language, getattr(info, "duration", None)

        try:
            loop = asyncio.get_event_loop()
            segments, lang, dur = await asyncio.wait_for(loop.run_in_executor(None, _do_transcribe), timeout=_transcription_timeout())
            return TranscriptResult(
                segments=segments,
                language=lang,
                duration=dur,
                status=SpeechRecognitionStatus.COMPLETED,
                model_name=f"faster-whisper-{self.config.model_size}",
                model_version="faster-whisper",
            )
        except Exception as exc:
            return TranscriptResult(
                segments=[],
                status=SpeechRecognitionStatus.FAILED,
                error_message=f"faster-whisper transcription failed: {exc}",
            )


# Factory function
_speech_analyzer: Optional[SpeechAnalyzer] = None


def get_speech_analyzer() -> SpeechAnalyzer | UnavailableSpeechAnalyzer:
    global _speech_analyzer
    if _speech_analyzer is None:
        try:
            fw_analyzer = FasterWhisperSpeechAnalyzer()
            if fw_analyzer.is_available:
                _speech_analyzer = fw_analyzer
            elif _transcription_enabled():
                # Legacy openai-whisper path is gated by the same opt-in:
                # never download/run a model while transcription is off.
                analyzer = WhisperSpeechAnalyzer()
                _speech_analyzer = analyzer if analyzer.is_available else UnavailableSpeechAnalyzer(
                    "Transcription disabled or Whisper not installed; set TRANSCRIPTION_ENABLED=true to enable (model downloads on first use)"
                )
            else:
                _speech_analyzer = UnavailableSpeechAnalyzer(
                    "Transcription disabled; set TRANSCRIPTION_ENABLED=true to enable (model downloads on first use)"
                )
        except Exception as exc:
            _speech_analyzer = UnavailableSpeechAnalyzer(str(exc))
    return _speech_analyzer


# Export for compatibility
SpeechAnalyzerProtocol = SpeechAnalyzer


# ---------------------------------------------------------------------------
# Top-level convenience functions (used by the backend API)
# ---------------------------------------------------------------------------

import asyncio as _asyncio
import os as _os
import tempfile as _tempfile
import logging as _logging

_logger = _logging.getLogger(__name__)


def _format_srt_time(seconds: float) -> str:
    """Convert float seconds to SRT timestamp format HH:MM:SS,mmm."""
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    millis = int(round((seconds - int(seconds)) * 1000))
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def generate_srt(segments: list, output_path: str) -> str:
    """Write SRT subtitle file from transcript segments.

    Each segment must have keys: ``start`` (float), ``end`` (float),
    ``text`` (str).  Word-level ``words`` list is optional and ignored for
    the SRT block-level format.

    Args:
        segments: List of segment dicts with start/end/text.
        output_path: File path where the ``.srt`` file will be written.

    Returns:
        The *output_path* that was written.
    """
    lines: list[str] = []
    for i, seg in enumerate(segments, start=1):
        start_ts = _format_srt_time(float(seg.get("start", seg.get("start_time", 0.0))))
        end_ts = _format_srt_time(float(seg.get("end", seg.get("end_time", 0.0))))
        text = seg.get("text", "").strip()
        lines.append(f"{i}\n{start_ts} --> {end_ts}\n{text}\n")

    srt_content = "\n".join(lines)
    _os.makedirs(_os.path.dirname(_os.path.abspath(output_path)), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(srt_content)
    return output_path


async def transcribe_video(
    video_path: str,
    srt_output_path: Optional[str] = None,
    language: Optional[str] = None,
    model_size: Optional[str] = None,
) -> dict:
    """Extract audio from *video_path* with FFmpeg then transcribe with Whisper.

    Steps:
      1. Run ``ffmpeg`` asynchronously to decode audio to 16-kHz mono WAV.
      2. Run Whisper (or faster-whisper) transcription in an executor thread.
      3. Optionally write an SRT file to *srt_output_path*.
      4. Return a normalised dict compatible with the backend API.

    Returns::

        {
            "segments": [
                {
                    "start": 0.0,
                    "end": 2.5,
                    "text": "Hello world",
                    "words": [{"word": "Hello", "start": 0.0, "end": 0.5}],
                }
            ],
            "language": "en",
            "srt_path": "/path/to/subtitles.srt" or None,
            "status": "completed" | "unavailable" | "failed",
            "error": None | "<message>",
        }

    If neither ``openai-whisper`` nor ``faster-whisper`` is installed the
    function returns gracefully with ``status="unavailable"`` instead of
    raising.
    """
    # ------------------------------------------------------------------
    # 1. Extract audio track to a temporary WAV file using FFmpeg
    # ------------------------------------------------------------------
    model_size = model_size or _transcription_model_size()
    language = language or _transcription_language()
    if not _transcription_enabled() and not _os.path.isdir(str(model_size)):
        return {"segments": [], "language": None, "srt_path": None,
                "status": "unavailable",
                "error": "Transcription disabled; set TRANSCRIPTION_ENABLED=true to enable faster-whisper (model downloads on first use)."}
    tmp_dir = _tempfile.mkdtemp(prefix="aivd_speech_")
    tmp_wav = _os.path.join(tmp_dir, "audio.wav")

    try:
        ffmpeg_bin = _os.getenv("FFMPEG_PATH", "ffmpeg")
        cmd = [
            ffmpeg_bin,
            "-y",
            "-i", video_path,
            "-vn",
            "-acodec", "pcm_s16le",
            "-ar", "16000",
            "-ac", "1",
            tmp_wav,
        ]
        proc = await _asyncio.create_subprocess_exec(
            *cmd,
            stdout=_asyncio.subprocess.PIPE,
            stderr=_asyncio.subprocess.PIPE,
        )
        _, stderr_bytes = await proc.communicate()
        if proc.returncode != 0:
            err = stderr_bytes.decode(errors="replace")
            _logger.error("FFmpeg audio extraction failed: %s", err)
            return {
                "segments": [],
                "language": None,
                "srt_path": None,
                "status": "failed",
                "error": f"FFmpeg audio extraction failed: {err[:500]}",
            }
    except FileNotFoundError:
        _logger.error("ffmpeg binary not found at %r", ffmpeg_bin)
        return {
            "segments": [],
            "language": None,
            "srt_path": None,
            "status": "failed",
            "error": "FFmpeg not found. Ensure ffmpeg is installed and in PATH.",
        }

    # ------------------------------------------------------------------
    # 2. Transcribe using faster-whisper (preferred) or openai-whisper
    # ------------------------------------------------------------------

    def _run_transcription() -> dict:
        """Blocking transcription call, executed in a thread-pool executor."""
        # Try faster-whisper first (CTranslate2 backend, faster & leaner)
        try:
            from faster_whisper import WhisperModel  # type: ignore
            model = WhisperModel(model_size, device="cpu", compute_type="int8")
            waveform = _wav_waveform(tmp_wav)
            segments_iter, info = model.transcribe(
                waveform if waveform is not None else tmp_wav,
                language=language,
                word_timestamps=True,
            )
            segments_out: list[dict] = []
            for seg in segments_iter:
                words = [
                    {"word": w.word, "start": w.start, "end": w.end}
                    for w in (seg.words or [])
                ]
                segments_out.append({
                    "start": seg.start,
                    "end": seg.end,
                    "text": _normalize_segment_text(seg.text.strip(), info.language),
                    "words": words,
                })
            return {"segments": segments_out, "language": info.language, "backend": "faster-whisper"}
        except ImportError:
            pass  # fall through to openai-whisper

        # Fallback: openai-whisper
        try:
            import whisper as _whisper  # type: ignore
            model = _whisper.load_model(model_size)
            result = model.transcribe(tmp_wav, language=language, word_timestamps=True)
            segments_out = []
            for seg in result.get("segments", []):
                raw_words = seg.get("words", [])
                words = [
                    {"word": w.get("word", ""), "start": w.get("start", 0.0), "end": w.get("end", 0.0)}
                    for w in raw_words
                ]
                segments_out.append({
                    "start": seg["start"],
                    "end": seg["end"],
                    "text": _normalize_segment_text(seg["text"].strip(), result.get("language")),
                    "words": words,
                })
            return {
                "segments": segments_out,
                "language": result.get("language"),
                "backend": "openai-whisper",
            }
        except ImportError:
            return {
                "segments": [],
                "language": None,
                "backend": None,
                "unavailable": True,
                "error": (
                    "No Whisper library found. Install faster-whisper or openai-whisper: "
                    "pip install faster-whisper"
                ),
            }

    loop = _asyncio.get_event_loop()
    try:
        transcription = await loop.run_in_executor(None, _run_transcription)
    except Exception as exc:
        _logger.exception("Transcription raised an unexpected exception")
        return {
            "segments": [],
            "language": None,
            "srt_path": None,
            "status": "failed",
            "error": str(exc),
        }
    finally:
        # Clean up temporary audio file
        try:
            _os.remove(tmp_wav)
            _os.rmdir(tmp_dir)
        except Exception:
            pass

    if transcription.get("unavailable"):
        return {
            "segments": [],
            "language": None,
            "srt_path": None,
            "status": "unavailable",
            "error": transcription.get("error"),
        }

    # ------------------------------------------------------------------
    # 3. Optionally write SRT file
    # ------------------------------------------------------------------
    srt_path_written: Optional[str] = None
    if srt_output_path:
        try:
            srt_path_written = generate_srt(transcription["segments"], srt_output_path)
        except Exception as exc:
            _logger.warning("Failed to write SRT file: %s", exc)

    return {
        "segments": transcription["segments"],
        "language": transcription.get("language"),
        "srt_path": srt_path_written,
        "status": "completed",
        "error": None,
    }
