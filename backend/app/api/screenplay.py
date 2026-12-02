"""Screenplay API (Phase 18): Screenplays, scenes, characters, dialogue, takes, Fountain parse."""

from __future__ import annotations

from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user, get_owned_project
from app.models import MediaAsset, Project, User
from app.models.screenplay import Character, DialogueLine, Scene, Screenplay, Take
from app.services.screenplay_service import (
    ScreenplayService,
    format_heading,
    parse_slugline,
)

router = APIRouter()
service = ScreenplayService()


def _parse_uuid(val: str, label: str = "UUID") -> UUID:
    try:
        return UUID(str(val))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid {label}") from exc


async def _get_owned_screenplay(
    db: AsyncSession, screenplay_id: str, user_id: UUID
) -> Screenplay:
    sp_uuid = _parse_uuid(screenplay_id, "screenplay_id")
    row = (
        await db.execute(
            select(Screenplay)
            .join(Project, Project.id == Screenplay.project_id)
            .where(Screenplay.id == sp_uuid, Project.user_id == user_id)
        )
    ).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Screenplay not found")
    return row


async def _get_owned_scene(
    db: AsyncSession, scene_id: str, user_id: UUID
) -> Scene:
    sc_uuid = _parse_uuid(scene_id, "scene_id")
    row = (
        await db.execute(
            select(Scene)
            .join(Screenplay, Screenplay.id == Scene.screenplay_id)
            .join(Project, Project.id == Screenplay.project_id)
            .where(Scene.id == sc_uuid, Project.user_id == user_id)
        )
    ).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Scene not found")
    return row


class ScreenplayCreate(BaseModel):
    project_id: str
    title: str
    author: Optional[str] = None


class ScriptParseImportRequest(BaseModel):
    project_id: str
    title: Optional[str] = None
    script_text: str = Field(..., min_length=1)


class SceneCreate(BaseModel):
    screenplay_id: str
    scene_number: str | int
    heading: Optional[str] = None
    setting: Optional[str] = None
    location: Optional[str] = None
    time_of_day: Optional[str] = None


class CharacterCreate(BaseModel):
    screenplay_id: str
    name: str
    description: Optional[str] = None


class DialogueCreate(BaseModel):
    scene_id: str
    character_id: str
    text: Optional[str] = None
    line_text: Optional[str] = None
    parenthetical: Optional[str] = None
    order_index: Optional[int] = None
    line_number: Optional[int] = None


class TakeLinkRequest(BaseModel):
    media_asset_id: str
    take_number: int = 1
    rating: Optional[int] = Field(None, ge=1, le=5)
    is_circle_take: bool = False
    notes: Optional[str] = None


@router.post("/", status_code=201)
async def create_screenplay(
    body: ScreenplayCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj_uuid = _parse_uuid(body.project_id, "project_id")
    proj = (
        await db.execute(
            select(Project).where(Project.id == proj_uuid, Project.user_id == current_user.id)
        )
    ).scalar_one_or_none()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")

    sp = Screenplay(project_id=proj.id, title=body.title, author=body.author)
    db.add(sp)
    await db.commit()
    await db.refresh(sp)
    return {"id": str(sp.id), "project_id": str(sp.project_id), "title": sp.title}


@router.post("/parse", status_code=201)
async def parse_and_create_screenplay(
    body: ScriptParseImportRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj_uuid = _parse_uuid(body.project_id, "project_id")
    proj = (
        await db.execute(
            select(Project).where(Project.id == proj_uuid, Project.user_id == current_user.id)
        )
    ).scalar_one_or_none()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")

    parsed = service.parse_script(
        body.script_text, default_title=body.title or f"{proj.name} Script"
    )
    sp = Screenplay(
        project_id=proj.id,
        title=body.title or parsed["title"],
        author=parsed.get("author"),
    )
    db.add(sp)
    await db.flush()

    char_map: dict[str, Character] = {}
    for char_name in parsed["characters"]:
        ch = Character(screenplay_id=sp.id, name=char_name)
        db.add(ch)
        await db.flush()
        char_map[char_name] = ch

    created_scenes = 0
    created_dialogue = 0
    for sc_data in parsed["scenes"]:
        sc = Scene(
            screenplay_id=sp.id,
            scene_number=str(sc_data["scene_number"]),
            setting=sc_data.get("setting"),
            location=sc_data.get("location"),
            time_of_day=sc_data.get("time_of_day"),
        )
        db.add(sc)
        await db.flush()
        created_scenes += 1

        for d in sc_data.get("dialogue", []):
            ch = char_map.get(d["character"])
            if not ch:
                ch = Character(screenplay_id=sp.id, name=d["character"])
                db.add(ch)
                await db.flush()
                char_map[d["character"]] = ch
            db.add(
                DialogueLine(
                    scene_id=sc.id,
                    character_id=ch.id,
                    text=d["text"],
                    parenthetical=d.get("parenthetical"),
                    order_index=int(d.get("order_index") or 1),
                )
            )
            created_dialogue += 1

    await db.commit()
    return {
        "id": str(sp.id),
        "title": sp.title,
        "scenes_count": created_scenes,
        "characters_count": len(char_map),
        "dialogue_count": created_dialogue,
    }


@router.get("/project/{project_id}")
async def list_screenplays(
    project_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj_uuid = _parse_uuid(project_id, "project_id")
    proj = (
        await db.execute(
            select(Project).where(Project.id == proj_uuid, Project.user_id == current_user.id)
        )
    ).scalar_one_or_none()
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")

    result = await db.execute(select(Screenplay).where(Screenplay.project_id == proj.id))
    return [
        {"id": str(s.id), "title": s.title, "author": s.author, "created_at": s.created_at.isoformat()}
        for s in result.scalars()
    ]


@router.get("/{screenplay_id}")
async def get_screenplay(
    screenplay_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    sp = await _get_owned_screenplay(db, screenplay_id, current_user.id)

    scenes = (
        await db.execute(
            select(Scene).where(Scene.screenplay_id == sp.id).order_by(Scene.scene_number)
        )
    ).scalars().all()
    characters = (
        await db.execute(select(Character).where(Character.screenplay_id == sp.id))
    ).scalars().all()
    char_names = {c.id: c.name for c in characters}

    scene_ids = [sc.id for sc in scenes]
    dialogue_by_scene: dict[UUID, list[dict]] = {sid: [] for sid in scene_ids}
    takes_by_scene: dict[UUID, list[dict]] = {sid: [] for sid in scene_ids}

    if scene_ids:
        lines = (
            await db.execute(
                select(DialogueLine)
                .where(DialogueLine.scene_id.in_(scene_ids))
                .order_by(DialogueLine.order_index.asc())
            )
        ).scalars().all()
        for ln in lines:
            dialogue_by_scene.setdefault(ln.scene_id, []).append(
                {
                    "id": str(ln.id),
                    "character_id": str(ln.character_id),
                    "character": char_names.get(ln.character_id, "CHARACTER"),
                    "text": ln.text,
                    "parenthetical": ln.parenthetical,
                    "order_index": ln.order_index,
                }
            )

        takes = (
            await db.execute(
                select(Take)
                .where(Take.scene_id.in_(scene_ids))
                .order_by(Take.take_number.asc())
            )
        ).scalars().all()
        for tk in takes:
            takes_by_scene.setdefault(tk.scene_id, []).append(
                {
                    "id": str(tk.id),
                    "media_asset_id": str(tk.media_asset_id),
                    "take_number": tk.take_number,
                    "rating": tk.rating,
                    "is_circle_take": tk.is_circle_take,
                    "notes": tk.notes,
                }
            )

    return {
        "id": str(sp.id),
        "project_id": str(sp.project_id),
        "title": sp.title,
        "author": sp.author,
        "scenes": [
            {
                "id": str(sc.id),
                "scene_number": sc.scene_number,
                "setting": sc.setting,
                "location": sc.location,
                "time_of_day": sc.time_of_day,
                "heading": format_heading(sc.setting, sc.location, sc.time_of_day, sc.scene_number),
                "dialogue": dialogue_by_scene.get(sc.id, []),
                "takes": takes_by_scene.get(sc.id, []),
            }
            for sc in scenes
        ],
        "characters": [{"id": str(c.id), "name": c.name, "description": c.description} for c in characters],
    }


@router.delete("/{screenplay_id}", status_code=204)
async def delete_screenplay(
    screenplay_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    sp = await _get_owned_screenplay(db, screenplay_id, current_user.id)
    await db.delete(sp)
    await db.commit()


@router.post("/scenes", status_code=201)
async def add_scene(
    body: SceneCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    sp = await _get_owned_screenplay(db, body.screenplay_id, current_user.id)
    parsed_setting, parsed_loc, parsed_tod = parse_slugline(body.heading or "")
    setting = body.setting or parsed_setting
    location = body.location or parsed_loc
    tod = body.time_of_day or parsed_tod

    scene = Scene(
        screenplay_id=sp.id,
        scene_number=str(body.scene_number),
        setting=setting,
        location=location,
        time_of_day=tod,
    )
    db.add(scene)
    await db.commit()
    await db.refresh(scene)
    return {
        "id": str(scene.id),
        "scene_number": scene.scene_number,
        "heading": format_heading(scene.setting, scene.location, scene.time_of_day, scene.scene_number),
    }


@router.delete("/scenes/{scene_id}", status_code=204)
async def delete_scene(
    scene_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    scene = await _get_owned_scene(db, scene_id, current_user.id)
    await db.delete(scene)
    await db.commit()


@router.post("/scenes/{scene_id}/takes", status_code=201)
async def link_scene_take(
    scene_id: str,
    body: TakeLinkRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    scene = await _get_owned_scene(db, scene_id, current_user.id)
    sp = await _get_owned_screenplay(db, str(scene.screenplay_id), current_user.id)
    media_uuid = _parse_uuid(body.media_asset_id, "media_asset_id")
    asset = (
        await db.execute(
            select(MediaAsset).where(
                MediaAsset.id == media_uuid,
                MediaAsset.project_id == sp.project_id,
            )
        )
    ).scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media asset not found in project")

    take = Take(
        scene_id=scene.id,
        media_asset_id=asset.id,
        take_number=body.take_number,
        rating=body.rating,
        is_circle_take=body.is_circle_take,
        notes=body.notes,
    )
    db.add(take)
    await db.commit()
    await db.refresh(take)
    return {
        "id": str(take.id),
        "scene_id": str(take.scene_id),
        "media_asset_id": str(take.media_asset_id),
        "take_number": take.take_number,
        "is_circle_take": take.is_circle_take,
    }


@router.post("/characters", status_code=201)
async def add_character(
    body: CharacterCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    sp = await _get_owned_screenplay(db, body.screenplay_id, current_user.id)
    char = Character(screenplay_id=sp.id, name=body.name, description=body.description)
    db.add(char)
    await db.commit()
    await db.refresh(char)
    return {"id": str(char.id), "name": char.name}


@router.post("/dialogue", status_code=201)
async def add_dialogue(
    body: DialogueCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    scene = await _get_owned_scene(db, body.scene_id, current_user.id)
    char_uuid = _parse_uuid(body.character_id, "character_id")
    char = (
        await db.execute(
            select(Character).where(
                Character.id == char_uuid,
                Character.screenplay_id == scene.screenplay_id,
            )
        )
    ).scalar_one_or_none()
    if not char:
        raise HTTPException(status_code=404, detail="Character not found in screenplay")

    content = body.text or body.line_text or ""
    if not content.strip():
        raise HTTPException(status_code=400, detail="Dialogue text is required")

    line = DialogueLine(
        scene_id=scene.id,
        character_id=char.id,
        text=content,
        parenthetical=body.parenthetical,
        order_index=int(body.order_index or body.line_number or 1),
    )
    db.add(line)
    await db.commit()
    await db.refresh(line)
    return {"id": str(line.id), "text": line.text, "line_text": line.text}


@router.post("/{screenplay_id}/generate-shotlist")
async def generate_shotlist(
    screenplay_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    full = await get_screenplay(screenplay_id, current_user=current_user, db=db)
    shots, note = await service.generate_shotlist(full["scenes"])
    resp = {"screenplay_id": screenplay_id, "shotlist": shots}
    if note:
        resp["note"] = note
    return resp
