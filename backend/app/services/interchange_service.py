"""Timeline Interchange Service (Phase 22): CMX 3600 EDL, FCPXML, XMEML, and OTIO."""

from __future__ import annotations

import json
import re
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timeline import TIMELINE_SCHEMA, normalize_timeline
from app.models.media import MediaAsset
from app.models.phase4 import Timeline, TimelineStatus
from app.models.project import Project


SUPPORTED_EXPORT_FORMATS = {"edl", "fcpxml", "xmeml", "otio"}


def _seconds_to_smpte(seconds: float, fps: float = 30.0) -> str:
    rate = max(1, int(round(fps)))
    total_frames = max(0, int(round(max(0.0, float(seconds)) * rate)))
    ff = total_frames % rate
    total_sec = total_frames // rate
    ss = total_sec % 60
    mm = (total_sec // 60) % 60
    hh = total_sec // 3600
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def _smpte_to_seconds(tc: str, fps: float = 30.0) -> float:
    parts = [int(p) for p in tc.strip().split(":")]
    if len(parts) != 4:
        raise ValueError(f"Invalid SMPTE timecode: {tc}")
    hh, mm, ss, ff = parts
    rate = max(1.0, float(fps))
    return (hh * 3600) + (mm * 60) + ss + (ff / rate)


def _rational(seconds: float, fps: float = 30.0) -> str:
    rate = max(1, int(round(fps)))
    frames = max(0, int(round(max(0.0, float(seconds)) * rate)))
    return f"{frames}/{rate}s"


@dataclass
class ExportArtifact:
    format: str
    filename: str
    mime_type: str
    content: str


class InterchangeService:
    """Exports and imports canonical timelines in industry-standard formats."""

    async def get_owned_timeline_and_assets(
        self, db: AsyncSession, timeline_id: str, user_id: UUID
    ) -> Tuple[Timeline, Project, Dict[str, MediaAsset]]:
        try:
            tl_uuid = UUID(str(timeline_id))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Invalid timeline_id UUID") from exc

        row = (
            await db.execute(
                select(Timeline, Project)
                .join(Project, Project.id == Timeline.project_id)
                .where(Timeline.id == tl_uuid, Project.user_id == user_id)
            )
        ).first()
        if not row:
            raise HTTPException(status_code=404, detail="Timeline not found")

        timeline, project = row
        assets = (
            await db.execute(
                select(MediaAsset).where(MediaAsset.project_id == project.id)
            )
        ).scalars().all()
        asset_map = {str(a.id): a for a in assets}
        return timeline, project, asset_map

    def _clip_label(
        self, clip: Dict[str, Any], asset_map: Dict[str, MediaAsset], idx: int
    ) -> str:
        source = clip.get("source") or {}
        asset_id = str(source.get("media_asset_id") or "")
        asset = asset_map.get(asset_id)
        if asset:
            return asset.original_filename
        return str(clip.get("label") or clip.get("id") or f"CLIP_{idx:03d}")

    def _clip_source_ref(
        self, clip: Dict[str, Any], asset_map: Dict[str, MediaAsset], idx: int
    ) -> str:
        source = clip.get("source") or {}
        asset_id = str(source.get("media_asset_id") or "")
        asset = asset_map.get(asset_id)
        if asset:
            return asset.storage_key
        return str(source.get("storage_key") or self._clip_label(clip, asset_map, idx))

    def export_timeline(
        self,
        *,
        timeline: Timeline,
        project: Project,
        asset_map: Dict[str, MediaAsset],
        fmt: str,
    ) -> ExportArtifact:
        normalized_fmt = fmt.lower().strip()
        if normalized_fmt == "xml":
            normalized_fmt = "fcpxml"
        if normalized_fmt == "aaf":
            raise HTTPException(
                status_code=501,
                detail="Native binary AAF export requires external libaaf/pyaaf2 C++ bindings; use OTIO, FCPXML, XMEML, or EDL.",
            )
        if normalized_fmt not in SUPPORTED_EXPORT_FORMATS:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported interchange format '{fmt}'. Supported: edl, fcpxml, xmeml, otio",
            )

        canonical = normalize_timeline(timeline.timeline_json)
        fps = float(canonical.get("fps") or 30.0)
        safe_title = re.sub(r"[^A-Za-z0-9_-]+", "_", project.name).strip("_") or "timeline"

        if normalized_fmt == "edl":
            content = self._to_edl(project.name, canonical, asset_map, fps)
            return ExportArtifact("edl", f"{safe_title}_v{timeline.version_number}.edl", "text/plain", content)
        if normalized_fmt == "fcpxml":
            content = self._to_fcpxml(project.name, canonical, asset_map, fps)
            return ExportArtifact("fcpxml", f"{safe_title}_v{timeline.version_number}.fcpxml", "application/xml", content)
        if normalized_fmt == "xmeml":
            content = self._to_xmeml(project.name, canonical, asset_map, fps)
            return ExportArtifact("xmeml", f"{safe_title}_v{timeline.version_number}.xml", "application/xml", content)

        content = self._to_otio(project.name, canonical, asset_map, fps)
        return ExportArtifact("otio", f"{safe_title}_v{timeline.version_number}.otio", "application/json", content)

    def _to_edl(
        self,
        title: str,
        canonical: Dict[str, Any],
        asset_map: Dict[str, MediaAsset],
        fps: float,
    ) -> str:
        lines = [f"TITLE: {title}", "FCM: NON-DROP FRAME", ""]
        edit_num = 1
        for track in canonical.get("tracks", []):
            track_code = "A" if str(track.get("type", "")).lower() == "audio" else "V"
            for clip in track.get("clips", []):
                label = self._clip_label(clip, asset_map, edit_num)
                reel = (re.sub(r"[^A-Za-z0-9_]", "", label.upper()) or "AX")[:8].ljust(8)
                src_in = _seconds_to_smpte(clip.get("source_start", 0.0), fps)
                src_out = _seconds_to_smpte(clip.get("source_end", 0.0), fps)
                rec_in = _seconds_to_smpte(clip.get("timeline_start", 0.0), fps)
                rec_out = _seconds_to_smpte(clip.get("timeline_end", 0.0), fps)
                lines.append(f"{edit_num:03d}  {reel} {track_code:<5} C        {src_in} {src_out} {rec_in} {rec_out}")
                lines.append(f"* FROM CLIP NAME: {label}")
                source = clip.get("source") or {}
                if source.get("media_asset_id"):
                    lines.append(f"* SOURCE ASSET ID: {source['media_asset_id']}")
                edit_num += 1
        return "\n".join(lines) + "\n"

    def _to_fcpxml(
        self,
        title: str,
        canonical: Dict[str, Any],
        asset_map: Dict[str, MediaAsset],
        fps: float,
    ) -> str:
        res_info = canonical.get("resolution") or {}
        width = str(res_info.get("width") or 1920)
        height = str(res_info.get("height") or 1080)
        rate_int = max(1, int(round(fps)))

        root = ET.Element("fcpxml", version="1.9")
        resources = ET.SubElement(root, "resources")
        ET.SubElement(
            resources,
            "format",
            id="r1",
            name=f"FFVideoFormat{height}p{rate_int}",
            frameDuration=f"1/{rate_int}s",
            width=width,
            height=height,
        )

        ref_ids: Dict[str, str] = {}
        asset_counter = 2
        for track in canonical.get("tracks", []):
            for idx, clip in enumerate(track.get("clips", []), 1):
                src_ref = self._clip_source_ref(clip, asset_map, idx)
                if src_ref not in ref_ids:
                    rid = f"r{asset_counter}"
                    asset_counter += 1
                    ref_ids[src_ref] = rid
                    label = self._clip_label(clip, asset_map, idx)
                    ET.SubElement(
                        resources,
                        "asset",
                        id=rid,
                        name=label,
                        src=f"file:///{src_ref.lstrip('/')}",
                        hasVideo="1" if str(track.get("type", "video")) != "audio" else "0",
                        hasAudio="1",
                    )

        library = ET.SubElement(root, "library")
        event = ET.SubElement(library, "event", name="AI Video Director Export")
        proj = ET.SubElement(event, "project", name=title)
        seq = ET.SubElement(
            proj,
            "sequence",
            format="r1",
            duration=_rational(canonical.get("total_duration", 0.0), fps),
        )
        spine = ET.SubElement(seq, "spine")

        for track in canonical.get("tracks", []):
            lane = str(track.get("track_index", 0))
            for idx, clip in enumerate(track.get("clips", []), 1):
                src_ref = self._clip_source_ref(clip, asset_map, idx)
                rid = ref_ids[src_ref]
                attrs = {
                    "ref": rid,
                    "name": self._clip_label(clip, asset_map, idx),
                    "offset": _rational(clip.get("timeline_start", 0.0), fps),
                    "start": _rational(clip.get("source_start", 0.0), fps),
                    "duration": _rational(clip.get("timeline_duration", 0.0), fps),
                }
                if lane != "0":
                    attrs["lane"] = lane
                ET.SubElement(spine, "asset-clip", **attrs)

        ET.indent(root, space="  ")
        return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")

    def _to_xmeml(
        self,
        title: str,
        canonical: Dict[str, Any],
        asset_map: Dict[str, MediaAsset],
        fps: float,
    ) -> str:
        rate_int = max(1, int(round(fps)))
        root = ET.Element("xmeml", version="4")
        seq = ET.SubElement(root, "sequence", id="sequence-1")
        ET.SubElement(seq, "name").text = title
        ET.SubElement(seq, "duration").text = str(int(round(canonical.get("total_duration", 0.0) * rate_int)))
        rate = ET.SubElement(seq, "rate")
        ET.SubElement(rate, "timebase").text = str(rate_int)
        ET.SubElement(rate, "ntsc").text = "FALSE"
        media = ET.SubElement(seq, "media")
        video = ET.SubElement(media, "video")
        audio = ET.SubElement(media, "audio")

        for track in canonical.get("tracks", []):
            is_audio = str(track.get("type", "")).lower() == "audio"
            track_el = ET.SubElement(audio if is_audio else video, "track")
            for idx, clip in enumerate(track.get("clips", []), 1):
                item = ET.SubElement(track_el, "clipitem", id=str(clip.get("id") or f"clip-{idx}"))
                ET.SubElement(item, "name").text = self._clip_label(clip, asset_map, idx)
                ET.SubElement(item, "start").text = str(int(round(clip.get("timeline_start", 0.0) * rate_int)))
                ET.SubElement(item, "end").text = str(int(round(clip.get("timeline_end", 0.0) * rate_int)))
                ET.SubElement(item, "in").text = str(int(round(clip.get("source_start", 0.0) * rate_int)))
                ET.SubElement(item, "out").text = str(int(round(clip.get("source_end", 0.0) * rate_int)))
                file_el = ET.SubElement(item, "file", id=f"file-{clip.get('id', idx)}")
                ET.SubElement(file_el, "name").text = self._clip_label(clip, asset_map, idx)
                ET.SubElement(file_el, "pathurl").text = f"file:///{self._clip_source_ref(clip, asset_map, idx).lstrip('/')}"

        ET.indent(root, space="  ")
        return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")

    def _to_otio(
        self,
        title: str,
        canonical: Dict[str, Any],
        asset_map: Dict[str, MediaAsset],
        fps: float,
    ) -> str:
        children_tracks: List[Dict[str, Any]] = []
        for track in canonical.get("tracks", []):
            kind = "Audio" if str(track.get("type", "")).lower() == "audio" else "Video"
            otio_clips: List[Dict[str, Any]] = []
            for idx, clip in enumerate(track.get("clips", []), 1):
                src_start = float(clip.get("source_start", 0.0))
                dur = float(clip.get("timeline_duration", 0.0))
                source = clip.get("source") or {}
                otio_clips.append(
                    {
                        "OTIO_SCHEMA": "Clip.2",
                        "name": self._clip_label(clip, asset_map, idx),
                        "source_range": {
                            "OTIO_SCHEMA": "TimeRange.1",
                            "start_time": {"OTIO_SCHEMA": "RationalTime.1", "value": src_start * fps, "rate": fps},
                            "duration": {"OTIO_SCHEMA": "RationalTime.1", "value": dur * fps, "rate": fps},
                        },
                        "media_reference": {
                            "OTIO_SCHEMA": "ExternalReference.1",
                            "target_url": self._clip_source_ref(clip, asset_map, idx),
                            "metadata": {"media_asset_id": source.get("media_asset_id")},
                        },
                    }
                )
            children_tracks.append(
                {
                    "OTIO_SCHEMA": "Track.1",
                    "name": track.get("id") or f"{kind}-1",
                    "kind": kind,
                    "children": otio_clips,
                }
            )

        payload = {
            "OTIO_SCHEMA": "Timeline.1",
            "name": title,
            "global_start_time": {"OTIO_SCHEMA": "RationalTime.1", "value": 0.0, "rate": fps},
            "tracks": {
                "OTIO_SCHEMA": "Stack.1",
                "name": "tracks",
                "children": children_tracks,
            },
        }
        return json.dumps(payload, indent=2)

    async def import_to_timeline(
        self,
        *,
        db: AsyncSession,
        project: Project,
        fmt: str,
        content: str,
        fps: float = 30.0,
    ) -> Timeline:
        normalized_fmt = fmt.lower().strip()
        tracks: List[Dict[str, Any]] = []

        if normalized_fmt == "otio":
            tracks = self._parse_otio(content)
        elif normalized_fmt == "edl":
            tracks = self._parse_edl(content, fps=fps)
        else:
            raise HTTPException(
                status_code=400,
                detail="Import currently supports 'edl' and 'otio' formats.",
            )

        canonical = normalize_timeline(
            {
                "schema": TIMELINE_SCHEMA,
                "fps": fps,
                "tracks": tracks,
                "metadata": {"imported_from": normalized_fmt},
            }
        )

        max_ver = (
            await db.execute(
                select(func.coalesce(func.max(Timeline.version_number), 0)).where(
                    Timeline.project_id == project.id
                )
            )
        ).scalar() or 0

        tl = Timeline(
            id=uuid.uuid4(),
            project_id=project.id,
            version_number=int(max_ver) + 1,
            timeline_json=canonical,
            total_duration=float(canonical.get("total_duration", 0.0)),
            status=TimelineStatus.DRAFT,
        )
        db.add(tl)
        await db.commit()
        await db.refresh(tl)
        return tl

    def _parse_edl(self, content: str, fps: float = 30.0) -> List[Dict[str, Any]]:
        video_clips: List[Dict[str, Any]] = []
        audio_clips: List[Dict[str, Any]] = []
        last_clip: Optional[Dict[str, Any]] = None

        pattern = re.compile(
            r"^(\d{3,4})\s+(\S+)\s+([VAva][A-Za-z0-9/]*)\s+\S+\s+(\d{2}:\d{2}:\d{2}:\d{2})\s+(\d{2}:\d{2}:\d{2}:\d{2})\s+(\d{2}:\d{2}:\d{2}:\d{2})\s+(\d{2}:\d{2}:\d{2}:\d{2})"
        )
        for raw_line in content.splitlines():
            line = raw_line.strip()
            m = pattern.match(line)
            if m:
                edit_id, reel, trk, s_in, s_out, r_in, r_out = m.groups()
                src_start = _smpte_to_seconds(s_in, fps)
                src_end = _smpte_to_seconds(s_out, fps)
                tl_start = _smpte_to_seconds(r_in, fps)
                tl_end = _smpte_to_seconds(r_out, fps)
                clip = {
                    "id": f"edl-{edit_id}",
                    "label": reel,
                    "source": {"storage_key": reel},
                    "source_start": src_start,
                    "source_end": max(src_start + 0.001, src_end),
                    "timeline_start": tl_start,
                    "timeline_duration": max(0.001, tl_end - tl_start),
                }
                if trk.upper().startswith("A"):
                    audio_clips.append(clip)
                else:
                    video_clips.append(clip)
                last_clip = clip
            elif line.startswith("* FROM CLIP NAME:") and last_clip is not None:
                name = line.split(":", 1)[1].strip()
                last_clip["label"] = name
                last_clip["source"]["storage_key"] = name
            elif line.startswith("* SOURCE ASSET ID:") and last_clip is not None:
                last_clip["source"]["media_asset_id"] = line.split(":", 1)[1].strip()

        tracks: List[Dict[str, Any]] = [{"id": "video-1", "type": "video", "track_index": 0, "clips": video_clips}]
        if audio_clips:
            tracks.append({"id": "audio-1", "type": "audio", "track_index": 1, "clips": audio_clips})
        return tracks

    def _parse_otio(self, content: str) -> List[Dict[str, Any]]:
        try:
            doc = json.loads(content)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="Invalid OTIO JSON") from exc

        raw_tracks = (doc.get("tracks") or {}).get("children") or []
        tracks: List[Dict[str, Any]] = []
        for idx, trk in enumerate(raw_tracks):
            kind = str(trk.get("kind") or "Video").lower()
            track_type = "audio" if kind == "audio" else "video"
            cursor = 0.0
            clips: List[Dict[str, Any]] = []
            for c_idx, item in enumerate(trk.get("children") or [], 1):
                if "Clip" not in str(item.get("OTIO_SCHEMA", "Clip")):
                    continue
                sr = item.get("source_range") or {}
                st = sr.get("start_time") or {}
                du = sr.get("duration") or {}
                rate = float(du.get("rate") or st.get("rate") or 30.0)
                src_start = float(st.get("value") or 0.0) / max(1.0, rate)
                duration = max(0.001, float(du.get("value") or 0.0) / max(1.0, rate))
                mr = item.get("media_reference") or {}
                meta = mr.get("metadata") or {}
                source: Dict[str, Any] = {}
                if mr.get("target_url"):
                    source["storage_key"] = mr["target_url"]
                if meta.get("media_asset_id"):
                    source["media_asset_id"] = meta["media_asset_id"]
                clips.append(
                    {
                        "id": f"otio-{idx}-{c_idx}",
                        "label": item.get("name") or f"Clip {c_idx}",
                        "source": source,
                        "source_start": src_start,
                        "source_end": src_start + duration,
                        "timeline_start": cursor,
                        "timeline_duration": duration,
                    }
                )
                cursor += duration
            tracks.append(
                {
                    "id": trk.get("name") or f"{track_type}-{idx + 1}",
                    "type": track_type,
                    "track_index": idx,
                    "clips": clips,
                }
            )
        return tracks or [{"id": "video-1", "type": "video", "track_index": 0, "clips": []}]
