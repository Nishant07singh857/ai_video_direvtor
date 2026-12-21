import uuid
from typing import Optional, List, Dict, Any
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import database
from app.models import Project, StoryCandidate, StoryStatus, VideoShot


@dataclass
class StoryRankingResult:
    """Ranking result for a story candidate."""
    story_candidate_id: uuid.UUID
    coherence_score: float
    engagement_score: float
    completeness_score: float
    footage_coverage_score: float
    confidence_score: float
    composite_score: float
    rank: Optional[int] = None
    details: Optional[Dict[str, Any]] = None


class StoryRankerService:
    """Ranks story candidates based on objective criteria.
    
    Ranking is deterministic and based only on available analysis data.
    """
    
    def __init__(self):
        self.weights = {
            "coherence": 0.25,
            "engagement": 0.20,
            "completeness": 0.25,
            "footage_coverage": 0.15,
            "confidence": 0.15,
        }
    
    async def rank_stories(
        self,
        project_id: uuid.UUID,
    ) -> List[StoryRankingResult]:
        """Rank all story candidates for a project."""
        async with database.async_session_maker() as db:
            # Verify project
            project_result = await db.execute(
                select(Project).where(Project.id == project_id)
            )
            project = project_result.scalar_one_or_none()
            if not project:
                raise ValueError(f"Project {project_id} not found")
            
            # Get all story candidates
            stories_result = await db.execute(
                select(StoryCandidate).where(
                    StoryCandidate.project_id == project_id,
                    StoryCandidate.status.in_([StoryStatus.GENERATED, StoryStatus.RANKED])
                )
            )
            stories = stories_result.scalars().all()
            
            if not stories:
                return []
            
            # Score each story
            rankings = []
            for story in stories:
                ranking = await self._score_story(db, story)
                rankings.append(ranking)
            
            # Sort by composite score
            rankings.sort(key=lambda r: r.composite_score, reverse=True)
            
            # Assign ranks and update status
            for i, ranking in enumerate(rankings):
                ranking.rank = i + 1
                
                # Update story status and rank
                story_result = await db.execute(
                    select(StoryCandidate).where(StoryCandidate.id == ranking.story_candidate_id)
                )
                story = story_result.scalar_one_or_none()
                if story:
                    story.rank = ranking.rank
                    story.status = StoryStatus.RANKED
            
            await db.commit()
            return rankings
    
    async def _score_story(
        self,
        db: AsyncSession,
        story: StoryCandidate,
    ) -> StoryRankingResult:
        """Calculate detailed ranking scores for a story."""
        
        details = {}
        
        # 1. Coherence (0-1) - How well the narrative arc holds together
        coherence = self._calculate_coherence(story)
        details["coherence"] = coherence
        
        # 2. Engagement (0-1) - Potential to hold viewer attention
        engagement = self._calculate_engagement(story)
        details["engagement"] = engagement
        
        # 3. Completeness (0-1) - How well the story covers available footage
        completeness = self._calculate_completeness(db, story)
        details["completeness"] = completeness
        
        # 4. Footage Coverage (0-1) - Percentage of available shots used
        footage_coverage = await self._calculate_footage_coverage(db, story)
        details["footage_coverage"] = footage_coverage
        
        # 5. Confidence (0-1) - From the generation process
        confidence = max(0.0, min(1.0, float(story.confidence or 0.0)))
        details["confidence"] = confidence
        
        # Grounded-evidence bonus: candidates built from real perception
        # events (or a validated LLM draft over them) cite detected
        # entities/texts with timestamps, so they outrank template-only
        # candidates of otherwise equal structure.  Deterministic and
        # capped; ungrounded candidates get no bonus.
        arc = story.narrative_arc or {}
        mode = arc.get("mode")
        grounded_bonus = 0.0
        if mode in ("deterministic_grounded_perception", "llm_grounded") and (
            arc.get("entities") or arc.get("grounded_texts")
        ):
            grounded_bonus = 0.05 if mode == "deterministic_grounded_perception" else 0.06
        details["mode"] = mode
        details["grounded_bonus"] = grounded_bonus

        # Composite score
        composite = min(1.0,
            self.weights["coherence"] * coherence +
            self.weights["engagement"] * engagement +
            self.weights["completeness"] * completeness +
            self.weights["footage_coverage"] * footage_coverage +
            self.weights["confidence"] * confidence +
            grounded_bonus
        )
        
        return StoryRankingResult(
            story_candidate_id=story.id,
            coherence_score=coherence,
            engagement_score=engagement,
            completeness_score=completeness,
            footage_coverage_score=footage_coverage,
            confidence_score=confidence,
            composite_score=composite,
            details=details,
        )

    def _calculate_coherence(self, story: StoryCandidate) -> float:
        """Deterministic 0..1 coherence score computed from verified narrative arc structure."""
        if not story.narrative_arc:
            return 0.0

        arc = story.narrative_arc
        score = 0.0
        acts = arc.get("acts") or []
        if acts:
            score += 0.40 if 1 <= len(acts) <= 5 else 0.20
            durations = [float(a.get("duration", 0) or 0) for a in acts if isinstance(a, dict)]
            if durations and all(d > 0 for d in durations):
                score += 0.25
        if arc.get("themes"):
            score += 0.20
        if arc.get("tone"):
            score += 0.15
        return round(max(0.0, min(1.0, score)), 4)

    def _calculate_engagement(self, story: StoryCandidate) -> float:
        """Deterministic 0..1 engagement rubric based on target duration, opening hook, and tone."""
        score = 0.0
        if story.estimated_duration and story.estimated_duration > 0:
            if story.estimated_duration <= 60:
                score += 0.45
            elif story.estimated_duration <= 180:
                score += 0.30
            elif story.estimated_duration <= 300:
                score += 0.18
            else:
                score += 0.05
        arc = story.narrative_arc or {}
        acts = arc.get("acts") or []
        if acts and isinstance(acts[0], dict):
            first_duration = float(acts[0].get("duration", 0) or 0)
            if 0 < first_duration <= 30:
                score += 0.35
        if arc.get("tone") in ("energetic", "emotional", "dramatic"):
            score += 0.20
        return round(max(0.0, min(1.0, score)), 4)

    def _calculate_completeness(self, db: AsyncSession, story: StoryCandidate) -> float:
        """Deterministic 0..1 completeness check over assigned shots, themes, and acts."""
        if not story.narrative_arc:
            return 0.0
        arc = story.narrative_arc
        score = 0.0
        if (arc.get("total_shots") or 0) > 0:
            score += 0.35
        if arc.get("themes"):
            score += 0.25
        acts = arc.get("acts") or []
        if acts and sum(int(a.get("shot_count", 0) or 0) for a in acts if isinstance(a, dict)) > 0:
            score += 0.40
        return round(max(0.0, min(1.0, score)), 4)

    async def _calculate_footage_coverage(
        self, db: AsyncSession, story: StoryCandidate
    ) -> float:
        """Percentage of available shots referenced by the story (0.0 when unmeasured)."""
        total_shots_result = await db.execute(
            select(VideoShot)
            .join(VideoShot.media_asset)
            .where(VideoShot.media_asset.has(project_id=story.project_id))
        )
        total_shots = len(total_shots_result.scalars().all())
        if total_shots == 0:
            return 0.0
        arc = story.narrative_arc or {}
        story_shots = int(arc.get("total_shots") or 0)
        if story_shots <= 0:
            return 0.0
        return round(min(1.0, story_shots / total_shots), 4)

  
        return 0.3
    
    async def get_rankings(
        self,
        project_id: uuid.UUID,
    ) -> List[Dict[str, Any]]:
        """Retrieve persisted story rankings for a project.

        Mirrors ShotRankerService.get_rankings: a read-only view of what
        rank_stories()/select_best_story() persisted (rank + status on the
        StoryCandidate row), ordered by rank. Candidates that have not been
        ranked yet (rank is NULL) are excluded, so an empty/unranked project
        returns [] instead of raising.
        """
        async with database.async_session_maker() as db:
            result = await db.execute(
                select(StoryCandidate)
                .where(
                    StoryCandidate.project_id == project_id,
                    StoryCandidate.rank.is_not(None),
                )
                .order_by(StoryCandidate.rank)
            )
            candidates = result.scalars().all()

            return [
                {
                    "id": str(c.id),
                    "project_id": str(c.project_id),
                    "story_candidate_id": str(c.id),
                    "title": c.title,
                    "status": c.status.value if hasattr(c.status, "value") else str(c.status),
                    "rank": c.rank,
                    "confidence": c.confidence,
                    "estimated_duration": c.estimated_duration,
                    "mode": (c.narrative_arc or {}).get("mode"),
                    "entities": (c.narrative_arc or {}).get("entities", []),
                }
                for c in candidates
            ]

    async def select_best_story(
        self,
        project_id: uuid.UUID,
    ) -> Optional[StoryCandidate]:
        """Select the highest-ranked story candidate."""
        rankings = await self.rank_stories(project_id)
        
        if not rankings:
            return None
        
        best = rankings[0]
        
        async with database.async_session_maker() as db:
            story_result = await db.execute(
                select(StoryCandidate).where(StoryCandidate.id == best.story_candidate_id)
            )
            story = story_result.scalar_one_or_none()
            if story:
                story.status = StoryStatus.SELECTED
                await db.commit()
        
        return story


# Singleton
_story_ranker_service: Optional["StoryRankerService"] = None


def get_story_ranker_service(): return StoryRankerService()

