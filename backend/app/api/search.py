import asyncio
from typing import List, Optional, Dict, Any
from uuid import UUID
import math
import re
from collections import Counter
from fastapi import APIRouter, Depends, Query, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, or_
from pydantic import BaseModel, Field
import logging

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models import MediaAsset, Project, TranscriptSegment, User, VideoShot, VideoScene, Keyframe

logger = logging.getLogger(__name__)

router = APIRouter(tags=["search"])

# sentence-transformers is an optional, undeclared dep: load at most once
# per process (never per request, never download weights in-request if
# the package is absent -- the failure is cached too).
_ST_MODEL: Any = None
_ST_UNAVAILABLE = False


def _semantic_scores(query_str: str, descriptions: List[str]) -> List[float] | None:
    global _ST_MODEL, _ST_UNAVAILABLE
    if _ST_UNAVAILABLE:
        return None
    try:
        from sentence_transformers import SentenceTransformer, util
        if _ST_MODEL is None:
            _ST_MODEL = SentenceTransformer("all-MiniLM-L6-v2")
        q_emb = _ST_MODEL.encode(query_str, convert_to_tensor=True)
        d_embs = _ST_MODEL.encode(descriptions, convert_to_tensor=True)
        sims = util.cos_sim(q_emb, d_embs)[0].tolist()
        return [round(max(0.0, float(x)), 2) for x in sims]
    except Exception:
        _ST_UNAVAILABLE = True
        return None


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# ---------------------------------------------------------------------------
# Existing Legacy Models
# ---------------------------------------------------------------------------

class SearchResult(BaseModel):
    id: UUID
    media_asset_id: UUID
    start_time: float
    end_time: float
    duration: float
    shot_index: int
    confidence: Optional[float]
    similarity: float

class SearchResponse(BaseModel):
    query: str
    results: List[SearchResult]


# ---------------------------------------------------------------------------
# Phase 10 Schemas: Shot Search & Transcript Search
# ---------------------------------------------------------------------------

class ShotSearchRequest(BaseModel):
    project_id: Optional[UUID] = None
    query: str = Field(..., min_length=1, description="Search query")
    limit: Optional[int] = Field(10, ge=1, le=100)

class ShotSearchItem(BaseModel):
    shot_id: UUID
    score: float
    start_time: float
    end_time: Optional[float] = None
    media_id: Optional[UUID] = None
    description: str
    thumbnail_url: str

class ShotSearchResponse(BaseModel):
    shots: List[ShotSearchItem]

class TranscriptSearchRequest(BaseModel):
    project_id: Optional[UUID] = None
    query: str = Field(..., min_length=1, description="Transcript text query")
    limit: Optional[int] = Field(10, ge=1, le=100)

class TranscriptSearchItem(BaseModel):
    segment_id: UUID
    text: str
    start_time: float
    end_time: float
    media_id: UUID

class TranscriptSearchResponse(BaseModel):
    results: List[TranscriptSearchItem]


# ---------------------------------------------------------------------------
# Helper: Text Tokenization & TF-IDF / Keyword Matching
# ---------------------------------------------------------------------------

def _tokenize(text: str) -> List[str]:
    return [w for w in re.findall(r"\b\w+\b", text.lower()) if len(w) > 1]

def _compute_keyword_score(query: str, doc_text: str, all_docs: List[str], doc_freq: Dict[str, int] | None = None) -> float:
    q_tokens = _tokenize(query)
    if not q_tokens:
        return 0.0
    doc_tokens = _tokenize(doc_text)
    if not doc_tokens:
        return 0.0

    q_set = set(q_tokens)
    d_set = set(doc_tokens)
    overlap = len(q_set & d_set) / len(q_set)
    if overlap == 0 and query.lower() not in doc_text.lower():
        return 0.0

    phrase_bonus = 0.35 if query.lower().strip() in doc_text.lower() else 0.0

    doc_counter = Counter(doc_tokens)
    q_counter = Counter(q_tokens)
    total_docs = len(all_docs) or 1

    dot = 0.0
    q_norm_sq = 0.0
    d_norm_sq = 0.0
    for term in q_set:
        df = doc_freq.get(term, 0) if doc_freq is not None else sum(1 for d in all_docs if term in d.lower())
        idf = math.log((total_docs + 1) / (df + 1)) + 1.0
        q_weight = (q_counter[term] / len(q_tokens)) * idf
        d_weight = (doc_counter.get(term, 0) / len(doc_tokens)) * idf
        dot += q_weight * d_weight
        q_norm_sq += q_weight ** 2

    for term, count in doc_counter.items():
        idf = 1.0
        d_weight = (count / len(doc_tokens)) * idf
        d_norm_sq += d_weight ** 2

    cosine = 0.0
    if q_norm_sq > 0 and d_norm_sq > 0:
        cosine = dot / (math.sqrt(q_norm_sq) * math.sqrt(d_norm_sq))

    raw_score = 0.45 * overlap + 0.35 * min(1.0, cosine * 2.0) + phrase_bonus
    score = max(0.1, min(0.99, raw_score))
    return round(score, 2)


# ---------------------------------------------------------------------------
# TASK 10A: POST /api/v1/search/shots
# ---------------------------------------------------------------------------

@router.post("/search/shots", response_model=ShotSearchResponse)
async def search_shots(
    payload: ShotSearchRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    TASK 10A: Embedding-based / semantic shot search.
    Compares query against shot descriptions, scenes, transcripts, and metadata.
    Uses sentence-transformers if available, otherwise keyword / TF-IDF matching.
    """
    try:
        query_str = payload.query.strip()
        if not query_str:
            return ShotSearchResponse(shots=[])

        # 1. Fetch shots within scope
        stmt = (
            select(VideoShot, MediaAsset.original_filename)
            .join(MediaAsset, MediaAsset.id == VideoShot.media_asset_id)
            .join(Project, Project.id == MediaAsset.project_id)
            .where(Project.user_id == current_user.id)
        )
        if payload.project_id is not None:
            stmt = stmt.where(Project.id == payload.project_id)

        stmt = stmt.order_by(VideoShot.start_time).limit(300)
        result = await db.execute(stmt)
        shot_rows = result.all()

        if not shot_rows:
            return ShotSearchResponse(shots=[])

        media_ids = list({row[0].media_asset_id for row in shot_rows})

        # 2. Fetch associated scenes, transcripts, and keyframes
        scenes_res = await db.execute(
            select(VideoScene).where(VideoScene.media_asset_id.in_(media_ids)).limit(5000)
        )
        scenes = scenes_res.scalars().all()

        trans_res = await db.execute(
            select(TranscriptSegment).where(TranscriptSegment.media_asset_id.in_(media_ids)).limit(5000)
        )
        transcripts = trans_res.scalars().all()

        kf_res = await db.execute(
            select(Keyframe).where(Keyframe.media_asset_id.in_(media_ids)).limit(5000)
        )
        keyframes = kf_res.scalars().all()

        # Group once by media (was: full nested scan per shot, O(N^2)).
        from collections import defaultdict
        scenes_by_media: Dict[Any, list] = defaultdict(list)
        for _s in scenes:
            scenes_by_media[_s.media_asset_id].append(_s)
        trans_by_media: Dict[Any, list] = defaultdict(list)
        for _t in transcripts:
            trans_by_media[_t.media_asset_id].append(_t)
        kf_by_shot = {k.shot_id: k for k in keyframes if k.shot_id}
        kf_by_media: Dict[Any, list] = defaultdict(list)
        for _k in keyframes:
            kf_by_media[_k.media_asset_id].append(_k)

        # Build corpus and descriptors for each shot
        shot_data_list = []
        all_descriptions = []

        for shot, filename in shot_rows:
            # Overlapping scenes
            overlapping_scenes = [
                s for s in scenes_by_media.get(shot.media_asset_id, [])
                if s.start_time <= shot.end_time
                and s.end_time >= shot.start_time
            ]
            scene_texts = [s.description for s in overlapping_scenes if s.description]
            scene_labels = [s.label for s in overlapping_scenes if s.label]

            # Overlapping transcripts
            overlapping_trans = [
                t for t in trans_by_media.get(shot.media_asset_id, [])
                if t.start_time <= shot.end_time
                and t.end_time >= shot.start_time
            ]
            trans_texts = [t.text for t in overlapping_trans if t.text]

            # Matching keyframe for thumbnail
            matching_kf = kf_by_shot.get(shot.id) or next(
                (k for k in kf_by_media.get(shot.media_asset_id, [])
                 if shot.start_time <= k.timestamp <= shot.end_time),
                None,
            )

            # Build readable description
            parts = []
            if getattr(shot, "description", None):
                parts.append(shot.description)
            if scene_texts:
                parts.append(" ".join(scene_texts))
            elif scene_labels:
                parts.append(" ".join(scene_labels))
            if trans_texts:
                parts.append(f'"{(" ".join(trans_texts))[:120]}"')
            if shot.cinematic_type:
                cin_name = shot.cinematic_type.value.replace("_", " ").capitalize()
                parts.append(f"{cin_name} shot")
            if not parts:
                parts.append(f"Shot {shot.shot_index} in {filename} ({shot.start_time:.1f}s - {shot.end_time:.1f}s)")

            full_desc = " - ".join(parts)
            all_descriptions.append(full_desc)

            # Thumbnail URL
            if matching_kf:
                thumb_url = f"/api/v1/keyframes/{matching_kf.id}"
            else:
                thumb_url = f"/api/v1/media/{shot.media_asset_id}/thumbnail"

            shot_data_list.append({
                "shot": shot,
                "description": full_desc,
                "thumbnail_url": thumb_url,
                "media_id": shot.media_asset_id,
            })

        # 3/4. Semantic scores if the optional model is installed (cached
        # process-wide), else TF-IDF with document frequencies computed
        # ONCE (was O(docs^2 x terms) rescans). CPU work off event loop.
        def _score_all() -> List[float]:
            semantic = _semantic_scores(query_str, all_descriptions)
            if semantic is not None:
                return semantic
            lowered = [d.lower() for d in all_descriptions]
            doc_freq = {
                term: sum(1 for d in lowered if term in d)
                for term in set(_tokenize(query_str))
            }
            return [
                _compute_keyword_score(
                    query_str, item["description"], all_descriptions, doc_freq)
                for item in shot_data_list
            ]
        scores = await asyncio.to_thread(_score_all)

        # 5. Filter and rank results
        ranked_items = []
        for item, score in zip(shot_data_list, scores):
            if score > 0:
                ranked_items.append(
                    ShotSearchItem(
                        shot_id=item["shot"].id,
                        score=score,
                        start_time=item["shot"].start_time,
                        end_time=item["shot"].end_time,
                        media_id=item["media_id"],
                        description=item["description"],
                        thumbnail_url=item["thumbnail_url"],
                    )
                )

        ranked_items.sort(key=lambda x: x.score, reverse=True)
        limit = payload.limit or 10
        return ShotSearchResponse(shots=ranked_items[:limit])

    except Exception as e:
        logger.exception("Error during shot search")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"An error occurred during shot search: {str(e)}",
        ) from e


# ---------------------------------------------------------------------------
# TASK 10B: POST /api/v1/search/transcript
# ---------------------------------------------------------------------------

@router.post("/search/transcript", response_model=TranscriptSearchResponse)
async def search_transcript(
    payload: TranscriptSearchRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    TASK 10B: Transcript text search.
    Searches TranscriptSegment model in DB using SQL LIKE / full-text search.
    """
    try:
        query_str = payload.query.strip().lower()
        if not query_str:
            return TranscriptSearchResponse(results=[])

        stmt = (
            select(TranscriptSegment)
            .join(MediaAsset, MediaAsset.id == TranscriptSegment.media_asset_id)
            .join(Project, Project.id == MediaAsset.project_id)
            .where(Project.user_id == current_user.id)
        )
        if payload.project_id is not None:
            stmt = stmt.where(Project.id == payload.project_id)

        # Exact phrase ILIKE search
        escaped_q = _escape_like(query_str)
        exact_stmt = stmt.where(TranscriptSegment.text.ilike(f"%{escaped_q}%", escape="\\"))
        exact_stmt = exact_stmt.order_by(TranscriptSegment.start_time).limit(payload.limit or 10)
        res = await db.execute(exact_stmt)
        segments = res.scalars().all()

        # If no exact match, fallback to word-level matches
        if not segments and len(query_str.split()) > 1:
            words = [w for w in query_str.split() if len(w) > 2]
            if words:
                word_stmt = stmt.where(
                    or_(*[TranscriptSegment.text.ilike(f"%{_escape_like(w)}%", escape="\\") for w in words])
                )
                word_stmt = word_stmt.order_by(TranscriptSegment.start_time).limit(payload.limit or 10)
                word_res = await db.execute(word_stmt)
                segments = word_res.scalars().all()

        results = [
            TranscriptSearchItem(
                segment_id=seg.id,
                text=seg.text,
                start_time=seg.start_time,
                end_time=seg.end_time,
                media_id=seg.media_asset_id,
            )
            for seg in segments
        ]

        return TranscriptSearchResponse(results=results)

    except Exception as e:
        logger.exception("Error during transcript search")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"An error occurred during transcript search: {str(e)}",
        ) from e


# ---------------------------------------------------------------------------
# Legacy GET /search endpoint (preserved)
# ---------------------------------------------------------------------------

@router.get("/search", response_model=SearchResponse)
async def search_video_segments(
    query: str = Query(..., min_length=1, description="Text query to search for in video segments"),
    limit: int = Query(10, ge=1, le=50, description="Maximum number of results to return"),
    project_id: Optional[UUID] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Search for video segments using semantic text search.
    Requires that VideoShot entities have embeddings computed and stored.
    """
    try:
        normalized_query = query.strip().lower()
        escaped_query = _escape_like(normalized_query)
        stmt = (
            select(VideoShot)
            .join(MediaAsset, MediaAsset.id == VideoShot.media_asset_id)
            .join(Project, Project.id == MediaAsset.project_id)
            .join(TranscriptSegment, TranscriptSegment.media_asset_id == MediaAsset.id)
            .where(
                Project.user_id == current_user.id,
                TranscriptSegment.text.ilike(f"%{escaped_query}%", escape="\\"),
            )
        )
        if project_id is not None:
            stmt = stmt.where(Project.id == project_id)
        stmt = stmt.order_by(VideoShot.start_time).limit(limit).distinct()
        result = await db.execute(stmt)
        shots = result.scalars().all()

        media_ids = list({s.media_asset_id for s in shots})
        trans_rows = []
        if media_ids:
            t_res = await db.execute(
                select(TranscriptSegment).where(TranscriptSegment.media_asset_id.in_(media_ids)).limit(5000)
            )
            trans_rows = t_res.scalars().all()

        all_texts = [t.text for t in trans_rows if t.text] or [normalized_query]
        search_results = []
        for shot in shots:
            shot_texts = [
                t.text for t in trans_rows
                if t.media_asset_id == shot.media_asset_id
                and t.text
                and t.start_time <= shot.end_time
                and t.end_time >= shot.start_time
            ]
            if not shot_texts:
                shot_texts = [
                    t.text for t in trans_rows
                    if t.media_asset_id == shot.media_asset_id and t.text
                ]
            combined = " ".join(shot_texts)
            sim = _compute_keyword_score(normalized_query, combined, all_texts) if combined else 0.0
            search_results.append(
                SearchResult(
                    id=shot.id,
                    media_asset_id=shot.media_asset_id,
                    start_time=shot.start_time,
                    end_time=shot.end_time,
                    duration=shot.duration,
                    shot_index=shot.shot_index,
                    confidence=shot.confidence,
                    similarity=sim,
                )
            )
        search_results.sort(key=lambda r: r.similarity, reverse=True)
        return SearchResponse(query=query, results=search_results)
        
    except Exception as e:
        logger.exception("Error during transcript search")
        raise HTTPException(status_code=500, detail="An error occurred during search") from e
