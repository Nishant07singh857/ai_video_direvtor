"""Perception service: YOLO object detection + OCR + Whisper transcript,
merged into grounded, timestamped storyline evidence.

Honesty / opt-in contract
-------------------------
* Nothing runs unless ``PERCEPTION_ENABLED=true`` (or detectors are
  explicitly injected, which is how tests exercise this boundary).
* Heavy deps (ultralytics/torch, paddleocr/paddlepaddle) are imported
  lazily inside the detector that needs them -- never at module import,
  never at startup.  Model weights download only on the first explicit
  perception run, which is exactly what enabling + running means.
* If perception is disabled, or an enabled detector's package/binary is
  missing, :class:`PerceptionUnavailable` is raised and the API returns
  501 with an install hint.  Detections are never fabricated.
* Transcript events reuse the existing faster-whisper transcription
  (``video_engine.audio.speech.transcribe_video``) and only when
  ``TRANSCRIPTION_ENABLED=true``; otherwise the run/summary says so.

Detectors are dependency-injected behind small protocols so tests (and
future engines) can substitute fakes at this boundary.
"""

from __future__ import annotations

import importlib.util
import inspect
import logging
import os
import shutil
import subprocess
import tempfile
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Protocol, Sequence
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.analysis import TranscriptSegment, VideoScene, VideoShot
from app.models.media import MediaAsset
from app.models.perception import PerceptionEvent
from app.models.project import Project

logger = logging.getLogger(__name__)

INSTALL_HINT = (
    "pip install -r backend/requirements-perception.txt and set "
    "PERCEPTION_ENABLED=true (model weights download on first explicit run)"
)

# Requested kind -> (stored kind, source).  "dialogue" is an alias for
# transcript lines; stored rows keep kind="transcript".
_KIND_ALIASES = {"dialogue": "transcript"}
_VISUAL_KINDS = ("object_detection", "ocr_text")
_ALL_KINDS = ("object_detection", "ocr_text", "transcript")


class PerceptionUnavailable(Exception):
    """Perception is disabled or a required optional dependency is missing.

    The API maps this to HTTP 501 -- an honest "not available", never a
    fabricated result.
    """


@dataclass
class SampledFrame:
    timestamp: float
    path: str


@dataclass
class Detection:
    label: str = ""
    text: Optional[str] = None
    confidence: Optional[float] = None
    bbox: Optional[dict] = None  # normalized x_min/y_min/x_max/y_max in 0..1
    start_time: float = 0.0
    end_time: float = 0.0
    model_name: Optional[str] = None


class ObjectDetector(Protocol):
    model_name: str

    def detect(self, frames: Sequence[SampledFrame]) -> list[Detection]:
        ...


class OcrDetector(Protocol):
    model_name: str

    def detect(self, frames: Sequence[SampledFrame]) -> list[Detection]:
        ...


# ---------------------------------------------------------------------------
# Frame sampling (ffmpeg; no OpenCV requirement on this path)
# ---------------------------------------------------------------------------

@contextmanager
def ffmpeg_frame_sampler(
    media_path: str,
    *,
    interval_seconds: float,
    max_frames: int,
    duration: Optional[float] = None,
    media_type: Optional[str] = None,
):
    """Yield sampled frames extracted with ffmpeg into a temp directory.

    Image assets yield themselves as a single frame at t=0.  The temp
    directory is removed when the context exits, so detectors must consume
    frames inside the ``with`` block.
    """
    if media_type == "image" or Path(media_path).suffix.lower() in {
        ".jpg", ".jpeg", ".png", ".webp", ".bmp",
    }:
        yield [SampledFrame(timestamp=0.0, path=media_path)]
        return

    ffmpeg = settings.FFMPEG_PATH or shutil.which("ffmpeg")
    if not ffmpeg:
        raise PerceptionUnavailable(
            "ffmpeg is required to sample frames for perception but was not found"
        )
    interval = max(0.1, float(interval_seconds))
    with tempfile.TemporaryDirectory(prefix="perception-frames-") as tmp:
        pattern = os.path.join(tmp, "frame_%06d.jpg")
        cmd = [
            ffmpeg, "-v", "error", "-i", media_path,
            "-vf", f"fps=1/{interval}", "-frames:v", str(max(1, int(max_frames))),
            "-q:v", "3", pattern,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
        if proc.returncode != 0:
            raise PerceptionUnavailable(
                f"ffmpeg frame sampling failed: {(proc.stderr or '').strip()[:300]}"
            )
        frames = [
            SampledFrame(timestamp=round(i * interval, 3), path=str(p))
            for i, p in enumerate(sorted(Path(tmp).glob("frame_*.jpg")))
        ]
        yield frames


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


# ---------------------------------------------------------------------------
# Real detectors (lazy heavy imports; weights download on first detect())
# ---------------------------------------------------------------------------

class YoloDetector:
    """Ultralytics YOLO wrapper.  Import + weight download happen lazily
    on the first explicit ``detect()`` call, never at construction."""

    def __init__(self, model_name: Optional[str] = None,
                 confidence_threshold: Optional[float] = None):
        self.model_name = model_name or settings.PERCEPTION_YOLO_MODEL
        self.confidence_threshold = (
            settings.PERCEPTION_CONFIDENCE_THRESHOLD
            if confidence_threshold is None else confidence_threshold
        )
        self._model = None

    def ensure_available(self) -> None:
        if not _module_available("ultralytics"):
            raise PerceptionUnavailable(
                "ultralytics is not installed; YOLO object detection is "
                f"unavailable. Install the optional stack: {INSTALL_HINT}"
            )

    def _load(self):
        self.ensure_available()
        if self._model is None:
            from ultralytics import YOLO  # heavy; downloads weights if absent

            self._model = YOLO(self.model_name)
        return self._model

    def detect(self, frames: Sequence[SampledFrame]) -> list[Detection]:
        if not frames:
            return []
        model = self._load()
        interval = settings.PERCEPTION_SAMPLE_INTERVAL_SECONDS
        detections: list[Detection] = []
        results = model.predict(
            [f.path for f in frames],
            conf=self.confidence_threshold,
            verbose=False,
        )
        for frame, result in zip(frames, results):
            names = getattr(result, "names", {}) or {}
            shape = getattr(result, "orig_shape", None)  # (h, w)
            boxes = getattr(result, "boxes", None)
            if boxes is None:
                continue
            for box in boxes:
                cls_id = int(box.cls.item()) if hasattr(box.cls, "item") else int(box.cls[0])
                conf = float(box.conf.item()) if hasattr(box.conf, "item") else float(box.conf[0])
                xyxy = box.xyxy[0].tolist() if hasattr(box.xyxy, "tolist") else list(box.xyxy[0])
                bbox = None
                if shape and shape[0] and shape[1]:
                    h, w = float(shape[0]), float(shape[1])
                    bbox = {
                        "x_min": round(xyxy[0] / w, 4), "y_min": round(xyxy[1] / h, 4),
                        "x_max": round(xyxy[2] / w, 4), "y_max": round(xyxy[3] / h, 4),
                    }
                detections.append(Detection(
                    label=str(names.get(cls_id, cls_id)),
                    confidence=round(conf, 4),
                    bbox=bbox,
                    start_time=frame.timestamp,
                    end_time=frame.timestamp + interval,
                    model_name=self.model_name,
                ))
        return detections


def _polygon_bbox(points: Any) -> Optional[dict]:
    """Normalize an OCR polygon (pixel coords, unknown frame size) as-is.

    PaddleOCR/EasyOCR polygons are in image pixels; without the frame size
    they cannot be normalized honestly, so they are stored under
    ``polygon_px`` instead of pretending to be 0..1 coordinates.
    """
    try:
        pts = [[float(x), float(y)] for x, y in points]
    except (TypeError, ValueError):
        return None
    return {"polygon_px": pts} if pts else None


class PaddleOcrDetector:
    """PaddleOCR wrapper (primary engine; heavy paddlepaddle dependency)."""

    model_name = "paddleocr"

    def __init__(self, lang: str = "en"):
        self.lang = lang
        self._ocr = None

    def ensure_available(self) -> None:
        if not _module_available("paddleocr"):
            raise PerceptionUnavailable(
                "paddleocr is not installed; OCR is unavailable. Install "
                f"the optional stack: {INSTALL_HINT} (or set "
                "PERCEPTION_OCR_ENGINE=tesseract for the light path)"
            )

    def _load(self):
        self.ensure_available()
        if self._ocr is None:
            from paddleocr import PaddleOCR  # heavy; downloads models if absent

            try:
                self._ocr = PaddleOCR(use_angle_cls=True, lang=self.lang, show_log=False)
            except TypeError:  # newer paddleocr dropped some kwargs
                self._ocr = PaddleOCR(lang=self.lang)
        return self._ocr

    def detect(self, frames: Sequence[SampledFrame]) -> list[Detection]:
        if not frames:
            return []
        ocr = self._load()
        interval = settings.PERCEPTION_SAMPLE_INTERVAL_SECONDS
        out: list[Detection] = []
        for frame in frames:
            raw = ocr.ocr(frame.path, cls=True) if hasattr(ocr, "ocr") else ocr.predict(frame.path)
            for text, conf, polygon in _parse_paddle_result(raw):
                if text.strip():
                    out.append(Detection(
                        label="ocr_text", text=text.strip(),
                        confidence=round(conf, 4) if conf is not None else None,
                        bbox=_polygon_bbox(polygon),
                        start_time=frame.timestamp,
                        end_time=frame.timestamp + interval,
                        model_name=self.model_name,
                    ))
        return out


def _parse_paddle_result(raw: Any) -> list[tuple[str, Optional[float], Any]]:
    """Parse both paddleocr 2.x (list-of-lines) and 3.x (dict) results."""
    items: list[tuple[str, Optional[float], Any]] = []
    if not raw:
        return items
    # 3.x predict(): list of dicts with rec_texts/rec_scores/rec_polys
    first = raw[0] if isinstance(raw, (list, tuple)) else raw
    if isinstance(first, dict) and "rec_texts" in first:
        texts = first.get("rec_texts") or []
        scores = first.get("rec_scores") or [None] * len(texts)
        polys = first.get("rec_polys") or [None] * len(texts)
        return [(str(t), (float(s) if s is not None else None), p)
                for t, s, p in zip(texts, scores, polys)]
    # 2.x ocr(): [[ [polygon, (text, conf)], ... ]] (one inner list per image)
    lines = first if isinstance(first, (list, tuple)) else []
    for line in lines or []:
        try:
            polygon, (text, conf) = line[0], line[1]
            items.append((str(text), float(conf), polygon))
        except (TypeError, ValueError, IndexError):
            continue
    return items


class EasyOcrDetector:
    model_name = "easyocr"

    def __init__(self, lang: str = "en"):
        self.lang = lang
        self._reader = None

    def ensure_available(self) -> None:
        if not _module_available("easyocr"):
            raise PerceptionUnavailable(
                "easyocr is not installed; OCR is unavailable. Install the "
                f"optional stack: {INSTALL_HINT}"
            )

    def detect(self, frames: Sequence[SampledFrame]) -> list[Detection]:
        if not frames:
            return []
        self.ensure_available()
        if self._reader is None:
            import easyocr  # heavy; downloads models if absent

            self._reader = easyocr.Reader([self.lang], gpu=False, verbose=False)
        interval = settings.PERCEPTION_SAMPLE_INTERVAL_SECONDS
        out: list[Detection] = []
        for frame in frames:
            reader = self._reader
            assert reader is not None
            for polygon, text, conf in reader.readtext(frame.path):
                if str(text).strip():
                    out.append(Detection(
                        label="ocr_text", text=str(text).strip(),
                        confidence=round(float(conf), 4),
                        bbox=_polygon_bbox(polygon),
                        start_time=frame.timestamp,
                        end_time=frame.timestamp + interval,
                        model_name=self.model_name,
                    ))
        return out


class TesseractOcrDetector:
    """Light OCR path: pytesseract + the system tesseract binary."""

    model_name = "tesseract"

    def ensure_available(self) -> None:
        if not _module_available("pytesseract") or not shutil.which("tesseract"):
            raise PerceptionUnavailable(
                "tesseract OCR is unavailable: it needs the `tesseract` "
                "system binary and the pytesseract package "
                "(pip install pytesseract; apt install tesseract-ocr)"
            )

    def detect(self, frames: Sequence[SampledFrame]) -> list[Detection]:
        if not frames:
            return []
        self.ensure_available()
        import pytesseract
        from PIL import Image

        interval = settings.PERCEPTION_SAMPLE_INTERVAL_SECONDS
        out: list[Detection] = []
        for frame in frames:
            with Image.open(frame.path) as image:
                data = pytesseract.image_to_data(
                    image, output_type=pytesseract.Output.DICT
                )
            words, confs = [], []
            for text, conf in zip(data.get("text", []), data.get("conf", [])):
                try:
                    conf_val = float(conf)
                except (TypeError, ValueError):
                    continue
                if str(text).strip() and conf_val >= 0:
                    words.append(str(text).strip())
                    confs.append(conf_val / 100.0)
            if words:
                out.append(Detection(
                    label="ocr_text", text=" ".join(words),
                    confidence=round(sum(confs) / len(confs), 4) if confs else None,
                    bbox=None,  # word boxes exist but a merged box would mislead
                    start_time=frame.timestamp,
                    end_time=frame.timestamp + interval,
                    model_name=self.model_name,
                ))
        return out


def default_ocr_detector() -> OcrDetector:
    engine = (settings.PERCEPTION_OCR_ENGINE or "paddleocr").strip().lower()
    if engine == "paddleocr":
        return PaddleOcrDetector()
    if engine == "easyocr":
        return EasyOcrDetector()
    if engine == "tesseract":
        return TesseractOcrDetector()
    raise PerceptionUnavailable(
        f"Unknown PERCEPTION_OCR_ENGINE={engine!r}; use paddleocr, easyocr, or tesseract"
    )


# ---------------------------------------------------------------------------
# Merging / serialization helpers
# ---------------------------------------------------------------------------

def merge_detections(
    detections: Iterable[Detection], *, gap_tolerance: float
) -> list[Detection]:
    """Merge consecutive same-label/text detections into time spans.

    The same object seen on adjacent sampled frames is one storyline fact
    ("person 0-6s"), not three.  The merged span keeps the highest
    confidence (and that frame's bbox).
    """
    ordered = sorted(detections, key=lambda d: (d.label, d.text or "", d.start_time))
    merged: list[Detection] = []
    for det in ordered:
        if (
            merged
            and merged[-1].label == det.label
            and (merged[-1].text or "") == (det.text or "")
            and det.start_time - merged[-1].end_time <= gap_tolerance
        ):
            cur = merged[-1]
            cur.end_time = max(cur.end_time, det.end_time)
            if (det.confidence or 0) > (cur.confidence or 0):
                cur.confidence = det.confidence
                cur.bbox = det.bbox
        else:
            merged.append(Detection(
                label=det.label, text=det.text, confidence=det.confidence,
                bbox=det.bbox, start_time=det.start_time, end_time=det.end_time,
                model_name=det.model_name,
            ))
    return sorted(merged, key=lambda d: (d.start_time, d.label, d.text or ""))


def serialize_event(event: PerceptionEvent) -> dict:
    return {
        "id": str(event.id),
        "project_id": str(event.project_id),
        "media_asset_id": str(event.media_asset_id),
        "shot_id": str(event.shot_id) if event.shot_id else None,
        "kind": event.kind,
        "label": event.label,
        "text": event.text,
        "confidence": event.confidence,
        "bbox": event.bbox,
        "start_time": event.start_time,
        "end_time": event.end_time,
        "source": event.source,
        "model_name": event.model_name,
        "created_at": event.created_at.isoformat() if event.created_at else None,
    }


def normalize_kinds(kinds: Optional[Sequence[str]]) -> list[str]:
    if not kinds:
        return list(_ALL_KINDS)
    normalized: list[str] = []
    for raw in kinds:
        kind = _KIND_ALIASES.get(str(raw).strip().lower(), str(raw).strip().lower())
        if kind not in _ALL_KINDS:
            raise ValueError(
                f"Unknown perception kind {raw!r}; valid kinds: "
                "object_detection, ocr_text, transcript (alias: dialogue)"
            )
        if kind not in normalized:
            normalized.append(kind)
    return normalized


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

@dataclass
class PerceptionService:
    """Orchestrates one perception run.  All heavy pieces are injectable.

    ``enabled=None`` reads ``settings.PERCEPTION_ENABLED``; injecting a
    detector counts as explicit enablement for that kind (the test seam).
    ``transcriber`` is an async/sync callable ``(media_path) -> segments``
    where each segment is a dict with start/end (or start_time/end_time)
    and text; the default reuses the existing Whisper transcription.
    """

    object_detector: Optional[ObjectDetector] = None
    ocr_detector: Optional[OcrDetector] = None
    frame_sampler: Optional[Callable[..., Any]] = None
    transcriber: Optional[Callable[[str], Any]] = None
    enabled: Optional[bool] = None
    _injected: bool = field(default=False, init=False)

    def __post_init__(self) -> None:
        self._injected = bool(
            self.object_detector or self.ocr_detector or self.transcriber
        )

    @property
    def is_enabled(self) -> bool:
        if self.enabled is not None:
            return self.enabled
        return bool(settings.PERCEPTION_ENABLED) or self._injected

    def _require_enabled(self) -> None:
        if not self.is_enabled:
            raise PerceptionUnavailable(
                "Perception is disabled (PERCEPTION_ENABLED=false). Enable "
                f"it explicitly to run YOLO/OCR: {INSTALL_HINT}"
            )

    def _detector_for(self, kind: str):
        if kind == "object_detection":
            return self.object_detector or YoloDetector()
        if kind == "ocr_text":
            return self.ocr_detector or default_ocr_detector()
        raise ValueError(kind)

    async def run_perception(
        self,
        db: AsyncSession,
        project: Project,
        media: MediaAsset,
        kinds: Optional[Sequence[str]] = None,
    ) -> dict:
        """Run the requested kinds for one media asset; replace prior rows.

        Idempotent per (media, kind, source): a re-run deletes that kind's
        previous events for this media and inserts the fresh set, in one
        transaction, and only after detection succeeded -- a failed run
        never wipes earlier evidence.
        """
        self._require_enabled()
        requested = normalize_kinds(kinds)
        notes: list[str] = []
        counts: dict[str, int] = {}

        from app.services.storage import get_storage_service

        media_path = get_storage_service().get_path(media.storage_key)
        if not os.path.isfile(media_path):
            raise PerceptionUnavailable(
                f"Media file not found in storage: {media.storage_key}"
            )

        # Fail fast on missing optional deps before sampling any frames.
        detectors = {}
        for kind in requested:
            if kind in _VISUAL_KINDS:
                detector = self._detector_for(kind)
                ensure = getattr(detector, "ensure_available", None)
                if callable(ensure):
                    ensure()
                detectors[kind] = detector

        visual = [k for k in requested if k in _VISUAL_KINDS]
        detections_by_kind: dict[str, list[Detection]] = {}
        if visual:
            if (media.media_type and str(media.media_type.value) == "audio"):
                notes.append(
                    "audio-only media: object_detection/ocr_text skipped "
                    "(no frames to sample)"
                )
            else:
                sampler = self.frame_sampler or ffmpeg_frame_sampler
                sampled = sampler(
                    media_path,
                    interval_seconds=settings.PERCEPTION_SAMPLE_INTERVAL_SECONDS,
                    max_frames=settings.PERCEPTION_MAX_FRAMES,
                    duration=media.duration,
                    media_type=str(media.media_type.value) if media.media_type else None,
                )
                if hasattr(sampled, "__enter__"):
                    with sampled as frames:
                        detections_by_kind = self._detect_visual(detectors, visual, frames)
                else:
                    detections_by_kind = self._detect_visual(
                        detectors, visual, list(sampled)  # type: ignore[arg-type]
                    )

        transcript_detections: Optional[list[Detection]] = None
        if "transcript" in requested:
            transcript_detections, note = await self._transcribe(db, media, media_path)
            if note:
                notes.append(note)

        shots = list((
            await db.execute(
                select(VideoShot)
                .where(VideoShot.media_asset_id == media.id)
                .order_by(VideoShot.start_time)
            )
        ).scalars().all())

        def shot_id_at(t: float) -> Optional[UUID]:
            for shot in shots:
                if shot.start_time <= t < shot.end_time:
                    return shot.id
            if shots and t == shots[-1].end_time:
                return shots[-1].id
            return None

        threshold = settings.PERCEPTION_CONFIDENCE_THRESHOLD
        gap = settings.PERCEPTION_SAMPLE_INTERVAL_SECONDS * 1.5
        plan: list[tuple[str, str, list[Detection]]] = []
        for kind in visual:
            source = "yolo" if kind == "object_detection" else "ocr"
            dets = [
                d for d in detections_by_kind.get(kind, [])
                if d.confidence is None or d.confidence >= threshold
            ]
            plan.append((kind, source, merge_detections(dets, gap_tolerance=gap)))
        if transcript_detections is not None:
            plan.append(("transcript", "whisper", transcript_detections))

        for kind, source, dets in plan:
            await db.execute(
                delete(PerceptionEvent).where(
                    PerceptionEvent.project_id == project.id,
                    PerceptionEvent.media_asset_id == media.id,
                    PerceptionEvent.kind == kind,
                    PerceptionEvent.source == source,
                )
            )
            for det in dets:
                start = max(0.0, float(det.start_time))
                end = max(start, float(det.end_time))
                if media.duration:
                    end = min(end, float(media.duration))
                db.add(PerceptionEvent(
                    project_id=project.id,
                    media_asset_id=media.id,
                    shot_id=shot_id_at(start),
                    kind=kind,
                    label=(det.label or "")[:255],
                    text=det.text,
                    confidence=det.confidence,
                    bbox=det.bbox,
                    start_time=round(start, 3),
                    end_time=round(end, 3),
                    source=source,
                    model_name=det.model_name,
                ))
            counts[kind] = len(dets)
        await db.commit()

        return {
            "project_id": str(project.id),
            "media_asset_id": str(media.id),
            "kinds": requested,
            "events_created": counts,
            "total_events_created": sum(counts.values()),
            "notes": notes,
        }

    def _detect_visual(self, detectors, visual, frames) -> dict[str, list[Detection]]:
        return {kind: list(detectors[kind].detect(frames)) for kind in visual}

    async def _transcribe(
        self, db: AsyncSession, media: MediaAsset, media_path: str
    ) -> tuple[Optional[list[Detection]], Optional[str]]:
        """Whisper transcript events, or (None, honest skip note)."""
        if self.transcriber is not None:
            raw = self.transcriber(media_path)
            if inspect.isawaitable(raw):
                raw = await raw
            return self._segments_to_detections(raw), None

        if not settings.TRANSCRIPTION_ENABLED:
            existing = (
                await db.execute(
                    select(TranscriptSegment.id)
                    .where(TranscriptSegment.media_asset_id == media.id)
                    .limit(1)
                )
            ).scalar_one_or_none()
            if existing:
                return None, (
                    "transcription not re-run (TRANSCRIPTION_ENABLED=false); "
                    "existing transcript segments are merged into the summary"
                )
            return None, (
                "transcript skipped: TRANSCRIPTION_ENABLED=false "
                "(Whisper is opt-in; enabling downloads the model on first use)"
            )

        # Reuse the existing faster-whisper transcription service.
        try:
            from video_engine.audio.speech import transcribe_video
        except ImportError as exc:  # pragma: no cover - repo layout guard
            raise PerceptionUnavailable(
                f"transcription service unavailable: {exc}"
            ) from exc
        result = await transcribe_video(video_path=media_path)
        if result.get("status") != "completed":
            raise PerceptionUnavailable(
                result.get("error")
                or "Whisper transcription unavailable (TRANSCRIPTION_ENABLED "
                   "is on but faster-whisper/model is not available)"
            )
        return self._segments_to_detections(result.get("segments") or []), None

    @staticmethod
    def _segments_to_detections(segments: Iterable[dict]) -> list[Detection]:
        out: list[Detection] = []
        for seg in segments or []:
            if not isinstance(seg, dict):
                continue
            text = str(seg.get("text") or "").strip()
            try:
                start = float(seg.get("start", seg.get("start_time")))
                end = float(seg.get("end", seg.get("end_time")))
            except (TypeError, ValueError):
                continue
            if text and end >= start >= 0:
                label = str(seg.get("speaker_id") or seg.get("language") or "dialogue")
                conf = seg.get("confidence")
                out.append(Detection(
                    label=label[:255], text=text,
                    confidence=float(conf) if conf is not None else None,
                    start_time=start, end_time=end,
                    model_name="faster-whisper",
                ))
        return sorted(out, key=lambda d: d.start_time)


def get_perception_service() -> PerceptionService:
    """FastAPI dependency / factory (tests override this for DI fakes)."""
    return PerceptionService()


# ---------------------------------------------------------------------------
# Summary: merge perception events + transcript segments + shots/scenes
# ---------------------------------------------------------------------------

async def build_perception_summary(db: AsyncSession, project_id: UUID) -> dict:
    """Timestamped, grounded storyline evidence for a project.

    Merges stored perception events with pre-existing transcript segments
    and shot/scene boundaries.  Purely deterministic aggregation of stored
    rows -- no LLM, no invented facts.  ``notes`` states plainly when a
    signal is absent because its opt-in switch is off.
    """
    events = (
        await db.execute(
            select(PerceptionEvent)
            .where(PerceptionEvent.project_id == project_id)
            .order_by(PerceptionEvent.start_time, PerceptionEvent.kind)
        )
    ).scalars().all()

    media_ids = (
        await db.execute(
            select(MediaAsset.id).where(MediaAsset.project_id == project_id)
        )
    ).scalars().all()

    segments: list[TranscriptSegment] = []
    shots: list[VideoShot] = []
    scenes: list[VideoScene] = []
    if media_ids:
        segments = list((
            await db.execute(
                select(TranscriptSegment)
                .where(TranscriptSegment.media_asset_id.in_(media_ids))
                .order_by(TranscriptSegment.start_time)
            )
        ).scalars().all())
        shots = list((
            await db.execute(
                select(VideoShot)
                .where(VideoShot.media_asset_id.in_(media_ids))
                .order_by(VideoShot.start_time)
            )
        ).scalars().all())
        scenes = list((
            await db.execute(
                select(VideoScene)
                .where(VideoScene.media_asset_id.in_(media_ids))
                .order_by(VideoScene.start_time)
            )
        ).scalars().all())

    # Media that already has whisper perception events: its raw transcript
    # segments are the same lines -- do not double-count them.
    media_with_transcript_events = {
        e.media_asset_id for e in events if e.kind in ("transcript", "dialogue")
    }

    timeline: list[dict] = [serialize_event(e) for e in events]
    for seg in segments:
        if seg.media_asset_id in media_with_transcript_events:
            continue
        timeline.append({
            "id": str(seg.id),
            "project_id": str(project_id),
            "media_asset_id": str(seg.media_asset_id),
            "shot_id": None,
            "kind": "transcript",
            "label": seg.speaker_id or seg.language or "dialogue",
            "text": seg.text,
            "confidence": seg.confidence,
            "bbox": None,
            "start_time": seg.start_time,
            "end_time": seg.end_time,
            "source": "whisper",
            "model_name": "transcript_segments",
            "created_at": seg.created_at.isoformat() if seg.created_at else None,
        })
    timeline.sort(key=lambda e: (e["start_time"], e["kind"], e["label"]))

    notes: list[str] = []
    if not settings.PERCEPTION_ENABLED:
        notes.append(
            "perception is disabled (PERCEPTION_ENABLED=false); stored "
            "events (if any) are shown, but no new YOLO/OCR run will start"
        )
    has_dialogue = any(e["kind"] in ("transcript", "dialogue") for e in timeline)
    if not has_dialogue and not settings.TRANSCRIPTION_ENABLED:
        notes.append(
            "no dialogue/transcript: TRANSCRIPTION_ENABLED=false "
            "(Whisper is opt-in)"
        )
    if not events:
        notes.append(
            "no perception events stored yet; run POST "
            "/projects/{id}/perception/run with perception enabled"
        )

    objects = Counter(
        e["label"] for e in timeline if e["kind"] == "object_detection" and e["label"]
    )
    ocr_texts = [
        {"start_time": e["start_time"], "end_time": e["end_time"], "text": e["text"]}
        for e in timeline if e["kind"] == "ocr_text" and e["text"]
    ]
    dialogue = [
        {"start_time": e["start_time"], "end_time": e["end_time"],
         "label": e["label"], "text": e["text"]}
        for e in timeline if e["kind"] in ("transcript", "dialogue") and e["text"]
    ]

    # Storyline beats: group grounded evidence by shot (scene fallback).
    boundaries = [
        {"id": str(s.id), "start_time": s.start_time, "end_time": s.end_time,
         "media_asset_id": str(s.media_asset_id), "boundary": "shot"}
        for s in shots
    ] or [
        {"id": str(s.id), "start_time": s.start_time, "end_time": s.end_time,
         "media_asset_id": str(s.media_asset_id), "boundary": "scene",
         "label": s.label, "description": s.description}
        for s in scenes
    ]
    beats: list[dict] = []
    for bound in boundaries:
        inside = [
            e for e in timeline
            if e["media_asset_id"] == bound["media_asset_id"]
            and bound["start_time"] <= e["start_time"] < bound["end_time"]
        ]
        beats.append({
            **bound,
            "objects": sorted({e["label"] for e in inside
                               if e["kind"] == "object_detection" and e["label"]}),
            "ocr_text": [e["text"] for e in inside
                         if e["kind"] == "ocr_text" and e["text"]],
            "dialogue": [e["text"] for e in inside
                         if e["kind"] in ("transcript", "dialogue") and e["text"]],
        })

    return {
        "project_id": str(project_id),
        "perception_enabled": bool(settings.PERCEPTION_ENABLED),
        "transcription_enabled": bool(settings.TRANSCRIPTION_ENABLED),
        "event_count": len(timeline),
        "counts_by_kind": dict(Counter(e["kind"] for e in timeline)),
        "counts_by_source": dict(Counter(e["source"] for e in timeline)),
        "objects": dict(objects.most_common()),
        "ocr_texts": ocr_texts,
        "dialogue": dialogue,
        "shots": [
            {"id": str(s.id), "media_asset_id": str(s.media_asset_id),
             "start_time": s.start_time, "end_time": s.end_time,
             "shot_index": s.shot_index}
            for s in shots
        ],
        "scenes": [
            {"id": str(s.id), "media_asset_id": str(s.media_asset_id),
             "start_time": s.start_time, "end_time": s.end_time,
             "scene_index": s.scene_index, "label": s.label,
             "description": s.description}
            for s in scenes
        ],
        "beats": beats,
        "timeline": timeline,
        "notes": notes,
    }
