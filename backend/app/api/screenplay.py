"""Screenplay API — Phase 18.

Full CRUD for screenplays, scenes, characters, and dialogue lines.
Also provides the LLM-powered breakdown → timeline shot-list generation.
"""

from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models import User, Project
from app.models.screenplay import Screenplay, Scene, Character, DialogueLine

router = APIRouter()


# ── Schemas ───────────────────────────────────────────────────────────────────

class ScreenplayCreate(BaseModel):
    project_id: str
    title: str
    author: Optional[str] = None


class SceneCreate(BaseModel):
    screenplay_id: str
    scene_number: int
    heading: str
    action: Optional[str] = None
    location: Optional[str] = None


class CharacterCreate(BaseModel):
    screenplay_id: str
    name: str
    description: Optional[str] = None


class DialogueCreate(BaseModel):
    scene_id: str
    character_id: str
    line_text: str
    line_number: int = 1


# ── Screenplay CRUD ───────────────────────────────────────────────────────────

@router.post("/", status_code=201)
async def create_screenplay(
    body: ScreenplayCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Verify project ownership
    res = await db.execute(
        select(Project).where(Project.id == body.project_id, Project.user_id == current_user.id)
    )
    if not res.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Project not found")

    sp = Screenplay(project_id=body.project_id, title=body.title, author=body.author)
    db.add(sp)
    await db.commit()
    await db.refresh(sp)
    return {"id": str(sp.id), "project_id": str(sp.project_id), "title": sp.title}


@router.get("/project/{project_id}")
async def list_screenplays(
    project_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(Project).where(Project.id == project_id, Project.user_id == current_user.id)
    )
    if not res.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Project not found")

    result = await db.execute(select(Screenplay).where(Screenplay.project_id == project_id))
    return [{"id": str(s.id), "title": s.title, "created_at": s.created_at.isoformat()} for s in result.scalars()]


@router.get("/{screenplay_id}")
async def get_screenplay(
    screenplay_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(select(Screenplay).where(Screenplay.id == screenplay_id))
    sp = res.scalar_one_or_none()
    if not sp:
        raise HTTPException(status_code=404, detail="Screenplay not found")

    scenes_res = await db.execute(
        select(Scene).where(Scene.screenplay_id == screenplay_id).order_by(Scene.scene_number)
    )
    scenes = scenes_res.scalars().all()

    chars_res = await db.execute(select(Character).where(Character.screenplay_id == screenplay_id))
    characters = chars_res.scalars().all()

    return {
        "id": str(sp.id),
        "title": sp.title,
        "author": sp.author,
        "scenes": [
            {
                "id": str(sc.id),
                "scene_number": sc.scene_number,
                "heading": sc.heading,
                "action": sc.action,
                "location": sc.location,
            }
            for sc in scenes
        ],
        "characters": [{"id": str(c.id), "name": c.name} for c in characters],
    }


@router.delete("/{screenplay_id}", status_code=204)
async def delete_screenplay(
    screenplay_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(select(Screenplay).where(Screenplay.id == screenplay_id))
    sp = res.scalar_one_or_none()
    if not sp:
        raise HTTPException(status_code=404, detail="Screenplay not found")
    await db.delete(sp)
    await db.commit()


# ── Scenes ─────────────────────────────────────────────────────────────────────

@router.post("/scenes", status_code=201)
async def add_scene(body: SceneCreate, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    scene = Scene(
        screenplay_id=body.screenplay_id,
        scene_number=body.scene_number,
        heading=body.heading,
        action=body.action,
        location=body.location,
    )
    db.add(scene)
    await db.commit()
    await db.refresh(scene)
    return {"id": str(scene.id), "scene_number": scene.scene_number, "heading": scene.heading}


@router.delete("/scenes/{scene_id}", status_code=204)
async def delete_scene(scene_id: str, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    res = await db.execute(select(Scene).where(Scene.id == scene_id))
    scene = res.scalar_one_or_none()
    if not scene:
        raise HTTPException(status_code=404, detail="Scene not found")
    await db.delete(scene)
    await db.commit()


# ── Characters ─────────────────────────────────────────────────────────────────

@router.post("/characters", status_code=201)
async def add_character(body: CharacterCreate, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    char = Character(screenplay_id=body.screenplay_id, name=body.name, description=body.description)
    db.add(char)
    await db.commit()
    await db.refresh(char)
    return {"id": str(char.id), "name": char.name}


# ── Dialogue ──────────────────────────────────────────────────────────────────

@router.post("/dialogue", status_code=201)
async def add_dialogue(body: DialogueCreate, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    line = DialogueLine(
        scene_id=body.scene_id,
        character_id=body.character_id,
        line_text=body.line_text,
        line_number=body.line_number,
    )
    db.add(line)
    await db.commit()
    await db.refresh(line)
    return {"id": str(line.id), "line_text": line.line_text}


# ── AI Breakdown → Shot List ───────────────────────────────────────────────────

@router.post("/{screenplay_id}/generate-shotlist")
async def generate_shotlist(
    screenplay_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Use LLM to break each scene into a recommended shot list."""
    res = await db.execute(select(Screenplay).where(Screenplay.id == screenplay_id))
    sp = res.scalar_one_or_none()
    if not sp:
        raise HTTPException(status_code=404, detail="Screenplay not found")

    scenes_res = await db.execute(
        select(Scene).where(Scene.screenplay_id == screenplay_id).order_by(Scene.scene_number)
    )
    scenes = scenes_res.scalars().all()

    # Build prompt and call LLM
    try:
        from app.services.swarm_orchestrator import call_llm
        scene_text = "\n".join(
            f"Scene {s.scene_number}: {s.heading}\n{s.action or ''}" for s in scenes
        )
        prompt = (
            "You are a professional cinematographer. "
            "Break the following screenplay scenes into a recommended shot list. "
            "For each shot, provide: shot_type (wide/medium/close), description, duration_seconds, scene_number.\n\n"
            f"{scene_text}\n\n"
            "Return JSON: {\"shots\": [{\"scene_number\": 1, \"shot_type\": \"wide\", \"description\": \"...\", \"duration_seconds\": 5}]}"
        )
        response = await call_llm(prompt)
        import json
        result = json.loads(response)
        return {"screenplay_id": screenplay_id, "shotlist": result.get("shots", [])}
    except Exception as e:
        # Graceful fallback: one wide shot per scene
        return {
            "screenplay_id": screenplay_id,
            "shotlist": [
                {"scene_number": s.scene_number, "shot_type": "wide",
                 "description": s.action or s.heading, "duration_seconds": 5}
                for s in scenes
            ],
            "note": f"LLM unavailable ({e}), using default shot list",
        }
