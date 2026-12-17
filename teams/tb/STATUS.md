# Team B Status — Gap 2 + 3 + 6 (prod / CI / DB / docs)

Branch: `fix/industry-level-remaining-7` (base d472315). Updated 2026-12-16.

- Gap 2 (prod first-boot): pgvector image in both compose files; extension
  migration e1a2b3c4d5f6 inserted before the Vector-column revision;
  frontend/public real assets + non-root/healthcheck/Node-20 frontend image,
  no npm fallback; postgresql-client-16 in backend image; per-project backup
  is project-scoped (no whole-DB dump), restore applies scoped rows,
  pg_dump password via PGPASSWORD env only.
- Gap 3 (CI prod path): backend-postgres job (pgvector + Redis services,
  alembic upgrade head + check), docker build + compose config job, route
  count assert (EXPECTED_ROUTE_COUNT), real mypy/ruff/eslint/coverage gates,
  requirements/pyproject drift test, health disk no longer gates status.
- Gap 6 (drift + docs): render_jobs.duration Float migration d3f4a5b6c7e8;
  9d5f4f5c3a21 + b4c8e91a2d3f frozen to explicit DDL; docs honesty pass
  (no file:/// links, corrected counts, Sep-29 P0 closure note, stale docs
  marked).

Unproven locally (no Docker/Postgres on host): live compose build/up,
Postgres migration run, pg_dump round-trip — CI jobs are the proof.
