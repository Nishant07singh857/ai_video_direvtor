## Project notes for agents

- There is NO graphify knowledge graph in this repo (the old instructions
  pointed at a `graphify-out/` directory that does not exist). Use grep /
  file reads for codebase questions.
- Counts that docs quote are CI-asserted where feasible: routes
  (`EXPECTED_ROUTE_COUNT` in `backend/tests/test_gap3_ci_contract.py`),
  env parity + doc counts (`backend/tests/test_root_cause_infra.py`).
  Update them in the same PR when they change.
- Env truth: root `.env.example` = prod compose; `backend/.env.example`
  = local dev. `docker-compose.prod.yml` forwards every Settings field
  via the single `x-backend-env` anchor -- do not hand-duplicate env
  lists per service.
- Runtime deps: `backend/requirements.txt`; test deps:
  `backend/requirements-dev.txt`. Keep `backend/pyproject.toml` in sync
  (drift test in `test_gap3_ci_contract.py`).
