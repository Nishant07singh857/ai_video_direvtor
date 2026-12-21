"""Content calendar persistence: DB-backed, owner-scoped entries.

Previously entries lived in process memory (lost on restart); these tests
prove create/list/update/delete round-trip through the database, that a
fresh service instance (and a fresh session) sees the same rows, and that
another user's entries stay invisible.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

from app.models import User
from app.services.content_calendar_service import ContentCalendarService

pytestmark = pytest.mark.asyncio

API = "/api/v1"


async def _other_user(db_session) -> User:
    from app.core.security import get_password_hash

    user = User(
        email=f"other-{uuid.uuid4().hex[:8]}@example.com",
        hashed_password=get_password_hash("otherpassword"),
        full_name="Other User",
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


async def test_calendar_crud_roundtrip(db_session, test_user, test_project):
    svc = ContentCalendarService()
    when = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    entry = await svc.create_entry(
        db_session, str(test_project.id), "Launch", "youtube", when,
        description="desc", tags=["a", "b"], owner_id=str(test_user.id),
    )
    assert entry.to_dict()["status"] == "draft"
    assert entry.to_dict()["tags"] == ["a", "b"]
    assert entry.to_dict()["project_id"] == str(test_project.id)

    listed = await svc.list_entries(
        db_session, project_id=str(test_project.id), owner_id=str(test_user.id)
    )
    assert [str(e.id) for e in listed] == [str(entry.id)]

    upcoming = await svc.get_upcoming(db_session, days=7, owner_id=str(test_user.id))
    assert str(entry.id) in [str(e.id) for e in upcoming]

    updated = await svc.update_entry(
        db_session, str(entry.id), owner_id=str(test_user.id),
        status="scheduled", title="Launch v2",
    )
    assert updated is not None
    assert updated.status == "scheduled" and updated.title == "Launch v2"

    assert await svc.delete_entry(
        db_session, str(entry.id), owner_id=str(test_user.id)
    ) is True
    assert await svc.get_entry(
        db_session, str(entry.id), owner_id=str(test_user.id)
    ) is None
    assert await svc.list_entries(db_session, owner_id=str(test_user.id)) == []


async def test_calendar_survives_new_service_instance(
    test_engine, db_session, test_user, test_project
):
    when = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    entry = await ContentCalendarService().create_entry(
        db_session, str(test_project.id), "Persisted", "instagram", when,
        owner_id=str(test_user.id),
    )
    entry_id = str(entry.id)

    # Brand-new service instance + brand-new session: row must come from DB.
    fresh_session = sessionmaker(
        test_engine, class_=AsyncSession, expire_on_commit=False
    )
    async with fresh_session() as session:
        found = await ContentCalendarService().get_entry(
            session, entry_id, owner_id=str(test_user.id)
        )
        assert found is not None
        assert found.title == "Persisted" and found.platform == "instagram"
        listed = await ContentCalendarService().list_entries(
            session, owner_id=str(test_user.id)
        )
        assert entry_id in [str(e.id) for e in listed]


async def test_calendar_cross_user_invisible(db_session, test_user, test_project):
    svc = ContentCalendarService()
    other = await _other_user(db_session)
    when = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    entry = await svc.create_entry(
        db_session, str(test_project.id), "Mine", "youtube", when,
        owner_id=str(test_user.id),
    )

    assert await svc.get_entry(db_session, str(entry.id), owner_id=str(other.id)) is None
    assert await svc.list_entries(db_session, owner_id=str(other.id)) == []
    assert await svc.get_upcoming(db_session, days=7, owner_id=str(other.id)) == []
    assert await svc.update_entry(
        db_session, str(entry.id), owner_id=str(other.id), title="hacked"
    ) is None
    assert await svc.delete_entry(
        db_session, str(entry.id), owner_id=str(other.id)
    ) is False
    # Owner still sees it untouched.
    mine = await svc.get_entry(db_session, str(entry.id), owner_id=str(test_user.id))
    assert mine is not None and mine.title == "Mine"


async def test_calendar_api_persists(client, auth_headers, test_project):
    when = (datetime.now(UTC) + timedelta(days=3)).isoformat()
    resp = await client.post(
        f"{API}/content-calendar/entries",
        json={"project_id": str(test_project.id), "title": "Via API",
              "platform": "tiktok", "scheduled_date": when, "tags": ["x"]},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    entry = resp.json()
    assert entry["status"] == "draft" and entry["tags"] == ["x"]

    resp = await client.get(f"{API}/content-calendar/entries", headers=auth_headers)
    assert entry["id"] in [e["id"] for e in resp.json()["entries"]]
    resp = await client.get(
        f"{API}/content-calendar/entries/{entry['id']}", headers=auth_headers
    )
    assert resp.status_code == 200 and resp.json()["title"] == "Via API"
