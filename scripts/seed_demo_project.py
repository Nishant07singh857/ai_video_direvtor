#!/usr/bin/env python3
"""Seed the demo user + sample project with a ready timeline.

    python scripts/seed_demo_project.py            # idempotent
    python scripts/seed_demo_project.py --force    # recreate demo project

Creates demo@ai-video-director.local (password: --password /
DEMO_USER_PASSWORD / default "demo12345" -- demo-only, badal lena) with
three FFmpeg-generated sample clips on a timeline, taaki editor pehli
baar khaali na dikhe.  Explicit command only; startup par kabhi nahi.
Local SQLite par tables missing hon to create_all kar deta hai (dev
convenience); PostgreSQL par pehle `alembic upgrade head` chalao.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))


async def _run(args: argparse.Namespace) -> int:
    from app.core.config import settings
    from app.core.database import Base, async_session_maker, engine
    from app.services.demo_seed import DemoSeedError, seed_demo_project
    import app.models  # noqa: F401  (register all tables)

    if str(settings.DATABASE_URL).lower().startswith("sqlite"):
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    try:
        async with async_session_maker() as db:
            result = await seed_demo_project(
                db, email=args.email, password=args.password,
                force=args.force)
    except DemoSeedError as exc:
        print(f"seed nahi hua: {exc}", file=sys.stderr)
        return 1
    state = "created" if result["created"] else "already present"
    print(f"demo project {state}: project_id={result['project_id']} "
          f"timeline_id={result['timeline_id']} "
          f"clips={result['clip_count']} "
          f"duration={result['total_duration']:.0f}s")
    print(f"login: {result['email']} (password: --password / "
          "DEMO_USER_PASSWORD / default demo12345)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--email", default="demo@ai-video-director.local")
    parser.add_argument("--password", default=None)
    parser.add_argument("--force", action="store_true",
                        help="existing demo project delete karke dobara banao")
    return asyncio.run(_run(parser.parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
