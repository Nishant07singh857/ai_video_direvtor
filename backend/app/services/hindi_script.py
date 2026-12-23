"""Backend re-export of the Urdu->Devanagari normalizer.

Canonical implementation lives in ``video_engine/audio/hindi_script.py``
(pure stdlib, shared with the Whisper transcription path).  The repo root
is on ``sys.path`` via ``app.main``; the file-load fallback keeps this
importable in test/CLI contexts where it is not.
"""

from __future__ import annotations

try:
    from video_engine.audio.hindi_script import (
        contains_arabic_script,
        normalize_hindi_script,
        urdu_to_devanagari,
    )
except ImportError:  # pragma: no cover - path fallback
    import importlib.util
    from pathlib import Path

    _path = (
        Path(__file__).resolve().parents[3]
        / "video_engine" / "audio" / "hindi_script.py"
    )
    _spec = importlib.util.spec_from_file_location("hindi_script", _path)
    assert _spec is not None and _spec.loader is not None
    _mod = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_mod)
    contains_arabic_script = _mod.contains_arabic_script
    normalize_hindi_script = _mod.normalize_hindi_script
    urdu_to_devanagari = _mod.urdu_to_devanagari

__all__ = [
    "contains_arabic_script",
    "normalize_hindi_script",
    "urdu_to_devanagari",
]
