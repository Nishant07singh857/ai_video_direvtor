# API Overview — AI Video Director

Contract-level overview of the HTTP/WebSocket API **as implemented**
(`backend/app/main.py` + `backend/app/api/*`). The authoritative per-endpoint
reference is the OpenAPI schema the running server generates:
`GET /openapi.json`, Swagger UI at `GET /docs`, ReDoc at `GET /redoc`
(all unauthenticated by default — restrict at the proxy in production, see
DEPLOYMENT.md §8). This document covers the cross-cutting rules every client
must follow; it does not duplicate every endpoint.

## 1. Base URL and versioning

- All application routes live under **`/api/v1`** (hardcoded router prefixes
  in `app/main.py`). Root routes: `GET /`, `GET /health`, `GET /metrics`.
- There is exactly one API version. No `/api/v2`, no version header, no
  content negotiation. Breaking changes would ship as a new prefix; none
  exists today, so clients should treat `/api/v1` as stable-but-evolving:
  additive fields/endpoints may appear without notice.
- `API_V1_PREFIX` in config does **not** move routes (it only prefixes
  signed-media URL strings) — do not change it (DEPLOYMENT.md §2.1).
- Release version is unified at `1.0.0`: `settings.APP_VERSION` feeds the
  FastAPI app version (OpenAPI `info.version`) and health payloads, and
  matches `backend/pyproject.toml` / `frontend/package.json`. It is not a
  client compatibility signal — use the `/api/v1` prefix.
- IDs are UUIDs. Timestamps are ISO-8601 (UTC in logs/manifests; DB
  timestamps serialise with their stored offset). JSON bodies unless noted
  (multipart upload, file download/stream, SSE progress, Prometheus text).

Route groups (prefix → module in `backend/app/api/`): `/api/v1` root groups
for health, auth, projects, media, editing, search, styles, AI director,
perception; sub-prefixed groups `/rendering`, `/color`, `/templates`,
`/rlhf` (+ alias `/correction-log`), `/admin` (router adds `/system`, so
`/api/v1/admin/system/*`), `/analysis`, `/ai-critic`, `/ai-memory`,
`/dataset-builder`, `/ai-provider`, `/audio-engine`, `/model-training`,
`/social-ai`, `/billing`, `/collaboration`, `/compositing`, `/effects`,
`/graphics`, `/image-editing`, `/media-management`, `/multicam`,
`/screenplay`, `/errors`, `/audio-mixer`, `/speed-ramp`, `/color-wheels`,
`/broll`, `/project-templates`, `/batch-export`, `/chapters`, `/thumbnail`,
`/smart-cut`, `/voice-dubbing`, `/content-calendar`, `/title-cards`,
`/script-to-video`, `/plugins`, `/motion-tracking`, `/interchange`,
`/privacy`. Exact paths/methods/schemas: `/openapi.json`.

## 2. Error shape

Every error response is JSON with a `detail` field and a `request_id`
(also returned as the `X-Request-ID` header on every response):

```json
{ "detail": "Project not found", "request_id": "9f2c…" }
```

- `detail` is a human-readable string for `HTTPException`s (4xx/5xx raised by
  handlers/middleware). Quote `request_id` in bug reports; it correlates to
  structured logs (RUNBOOK §4).
- **422 validation errors**: `detail` is a *list* of FastAPI/Pydantic error
  objects (`loc`, `msg`, `type`, …), plus `request_id`:

  ```json
  { "detail": [ { "loc": ["body", "email"], "msg": "…", "type": "…" } ],
    "request_id": "9f2c…" }
  ```

- **503 database unavailable**: SQLAlchemy errors are mapped to
  `{"detail": "Database unavailable. Retry shortly.", ...}` — no stack trace
  or connection details leak. Safe to retry with backoff.
- **500**: unhandled exceptions map to
  `{"detail": "Internal server error.", ...}`; details are in server logs
  under the same `request_id` (`event: "unhandled_exception"`).
- **429**: `{"detail": "Rate limit exceeded. Retry shortly.", ...}`.
  No `Retry-After` header is sent today — back off ≥60 s window-aware
  (see §5).
- **403 CSRF**: `{"detail": "CSRF token missing or invalid", ...}` (§3.3).
- Status-code conventions actually used: `400` invalid input/state,
  `401` missing/invalid/revoked credentials (with
  `WWW-Authenticate: Bearer`), `403` authenticated but not allowed
  (role, ownership on signed-media issue, CSRF, expired/invalid signed URL),
  `404` not found **or not a project member** (existence hiding),
  `409` optimistic-locking conflict (timeline `expected_version`),
  `422` schema validation, `429` rate limit, `500` server fault,
  `501` optional feature disabled/unavailable (transcription, perception,
  LLM — honest "not configured", never fabricated output),
  `503` dependency/queue unavailable. Async job creation returns `202`
  (renders) with a job id to poll; there is no webhook/callback mechanism.
- **Idempotency-Key** is supported on media upload, preview/export render
  creation, and auto-editor POSTs: send a unique key per intent; a retry
  with the same key+request replays the first response, the same key with
  a different request is `422`, and a duplicate still in flight is
  `409` + `Retry-After`. Other POSTs have no idempotency support --
  reconcile by listing/polling rather than blind-retrying them.

## 3. Authentication flow

### 3.1 Register / login / logout / me

```http
POST /api/v1/auth/register        { "email": "...", "password": "...", "full_name": "..." }
→ 201 UserResponse { id, email, full_name, is_active, is_superuser, created_at, updated_at }
→ 400 "Email already registered"   (email normalised: trimmed + lowercased)
   Password: min 8 chars (schema), bcrypt-hashed; >72-byte passwords are
   truncated to 72 bytes before hashing (bcrypt limit, applied consistently
   at register + login).

POST /api/v1/auth/login           Content-Type: application/x-www-form-urlencoded
                                   username=<email>&password=<password>   (OAuth2 form, field is "username")
→ 200 { "access_token": "<jwt>", "token_type": "bearer" }
   + Set-Cookie: access_token=<jwt>; HttpOnly; SameSite=Lax; Path=/; Max-Age=1800 (; Secure in production)
   + Set-Cookie: csrf_token=<random>; SameSite=Lax; Path=/; Max-Age=1800   (readable by JS, by design)
→ 401 "Incorrect username or password"  (also for inactive users; no enumeration distinction)

GET  /api/v1/auth/me              → 200 UserResponse | 401
POST /api/v1/auth/logout          → 200 { "status": "logged_out" }; revokes the presented token's jti,
                                     clears both cookies. Accepts Bearer or cookie token.
```

Tokens: JWT, `HS256` (configurable `ALGORITHM`), claims `sub` (user UUID),
`exp`, `jti`; lifetime `ACCESS_TOKEN_EXPIRE_MINUTES` (default 30). **No
refresh token, no OAuth/social login, no password-reset endpoint** in the API
today — expiry or forgotten password means re-login / operator intervention.
Inactive users (`is_active=false`) are rejected at login and on every
authenticated request.

### 3.2 Presenting credentials

Either transport works on every authenticated endpoint:

- `Authorization: Bearer <jwt>` — for API clients/scripts. CSRF-exempt.
- `access_token` cookie — for browsers. Mutations additionally require CSRF
  (§3.3).

If both are present, Bearer wins. Tokens in URL query strings are **not**
accepted for HTTP endpoints (deliberately — they leak into logs/history);
the two exceptions are signed media URLs (§4) and the collaboration
WebSocket (§7), each with their own rules.

Revocation: logout denylists the `jti` in Redis until natural expiry
(process-local fallback). If Redis is unreachable, revocation checks fail
open — a logged-out token may authenticate until expiry (max 30 min by
default). Clients must still discard tokens on logout.

### 3.3 CSRF (cookie clients only)

For `POST|PUT|PATCH|DELETE` requests that carry the `access_token` cookie
and **no** `Authorization` header, the `X-CSRF-Token` header must equal the
`csrf_token` cookie (constant-time compare), else `403`. Exempt: login,
register, and `/api/v1/collaboration/review/*` (review-link feedback).
Bearer-authenticated requests never need CSRF headers. CORS allows headers
`Authorization`, `Content-Type`, `Range`, `X-CSRF-Token` from origins in
`BACKEND_CORS_ORIGINS`, with credentials.

### 3.4 Authorisation (RBAC)

- Project roles ranked `viewer(1) < reviewer(2) < editor(3) < admin(4) <
  owner(5)`; each endpoint requires a minimum role. Non-members and
  nonexistent projects both return `404 "Project not found"`; members with
  insufficient role get `403 "Requires <role> role or higher (current: …)"`.
- Owner-only helpers (e.g. backup create/list/restore, media signed-url
  issue) return `404`/`403` for non-owners as implemented per endpoint —
  check OpenAPI + behaviour, do not assume uniformity.
- `is_superuser` is required only for `GET /api/v1/admin/system/audit-log`
  (see §6).

## 4. Media access

- Upload: `POST /api/v1/projects/{project_id}/media` (multipart, streamed,
  SHA-256 verified, `MAX_UPLOAD_SIZE` default 5 GiB). A resumable chunked
  protocol also exists (`POST .../media/uploads`, `PUT .../uploads/{id}/chunk`;
  see `docs/UPLOAD_RESUME_RECOVERY.md`) for large files on flaky links.
- Authenticated stream: `GET /api/v1/media/{media_id}/stream` (owner/member
  checked, `Accept-Ranges: bytes` for seeking).
- Signed URLs: `GET /api/v1/media/{media_id}/signed-url?ttl_seconds=300&kind=source`
  (authenticated owner; `ttl_seconds` 30–3600, `kind` ∈
  `source|proxy|thumbnail`) →
  `{ media_id, kind, expires_at, signed_url }` where `signed_url` is
  `/api/v1/media/{id}/signed?expires=…&kind=…&sig=<HMAC-SHA256>`.
  `GET …/signed` needs no login: the signature is a bearer capability until
  expiry (`403` on expired/invalid). If the caller *also* presents a token,
  ownership + revocation are enforced and a mismatch is `403` — so do not
  attach another user's token when fetching a shared signed URL. Treat
  signed URLs as secrets; keep TTLs short. Rotating `SECRET_KEY` invalidates
  all outstanding signed URLs.
- There is no public/static media URL. `storage_key` values in media
  responses are internal identifiers, not fetchable URLs.

## 5. Rate limits

- Global per-client-IP sliding window: **240 requests / 60 s**, enforced in
  middleware before routing. Exceeding it returns `429` (§2) and increments
  `http_rate_limited_total`.
- Exempt: probe/scrape paths (`/health`, `/metrics`,
  `/api/v1/health*`) and the `test`/`testing` environments. Everything else
  counts, including login/register (no separate stricter auth limit today —
  put edge throttling in front of auth if credential stuffing is a concern).
- The limiter is **in-process**: effective limit = 240 × (API workers ×
  replicas) per IP, buckets reset on restart, and behind a proxy without
  forwarded-header trust all users share the proxy's bucket
  (DEPLOYMENT.md §5). No `X-RateLimit-*` headers are emitted; clients should
  implement exponential backoff on `429` and avoid polling faster than
  ~1 req/s per job (progress polling counts against the limit).

## 6. Admin / operations endpoints (`/api/v1/admin/system/*`)

Verified auth per endpoint — **not** uniformly superuser-gated, despite what
older README text implies:

| Endpoint | Auth | Purpose |
|---|---|---|
| `GET /stats` | any user | Counts; global `user_count` only for superusers, else `1`; project/job/storage scoped to caller. `open_errors` is global. |
| `GET /metrics` | any user | JSON metrics snapshot (per-process). |
| `GET /metrics/prometheus` | any user | Same series as root `/metrics`, authenticated. |
| `POST /recover?stale_minutes=30` | any user | Stalled-job sweep + temp cleanup (RUNBOOK §6.3). Mutating — restrict at proxy if needed. |
| `POST /projects/{id}/backup`, `POST /backup/{id}` | project owner | Create project backup ZIP. |
| `GET /projects/{id}/backups` | project owner | List that project's backup ZIPs. |
| `POST /projects/{id}/restore` | project owner | Restore ZIP into project. |
| `POST /restore` | any user (archive owner checked) | Restore deleted project from ZIP already in `BACKUPS_ROOT`. |
| `GET /projects` | any user | Own projects; all projects for superusers. |
| `GET /eval`, `GET /benchmark` | any user | On-demand AI eval / performance benchmark (can be expensive — do not poll). |
| `GET /audit-log` | **superuser** | Last 50 error/security events. |
| `GET /queues` | any user | Celery queue topology + routes. |
| `GET /deployment-check` | any user | Production-config audit booleans (no secret values). |

Unauthenticated operations surface: `GET /health*`, `GET /metrics`,
`GET /docs`, `GET /openapi.json` (§1). Restrict at the proxy in production.

## 7. WebSocket collaboration

`WS /api/v1/collaboration/ws/projects/{project_id}` — real-time cursor/lock/
comment/presence broadcast to project members.

- Auth: `?token=<jwt>` query parameter or `access_token` cookie. Signature,
  expiry, and project membership are checked; **JTI revocation is not**
  (logged-out tokens work until expiry). Close codes: `4401` unauthenticated,
  `4400` malformed ids, `4404` not a member/project missing.
- Messages: JSON objects; server rebroadcasts with `user_id`, `role`,
  `project_id`, `online_peers` injected. No schema versioning, no ack/
  ordering guarantees, no replay/history — reconnecting clients must refetch
  state over REST.
- Rooms are in-process: peers must land on the same API worker/replica to
  see each other (sticky sessions required at scale; ARCHITECTURE.md §5).
- Query-string tokens can leak into proxy logs — configure log scrubbing for
  this path, and keep token lifetimes short.

Review links: `GET /api/v1/collaboration/review/{token}` and
`POST …/review/{token}/feedback` (201) are token-link based (no login) and
CSRF-exempt; treat review tokens as bearer secrets with the same care as
signed URLs.

## 8. Pagination, filtering, concurrency

- No single global pagination contract. List endpoints that paginate use
  `page` (≥1, default 1) + `page_size` (1–100, default 20) and return
  `{ <items>, total, page, page_size }` (e.g. projects, media); others use
  `limit` (e.g. errors: default 50, max 500) or return full lists. Always
  check the endpoint's OpenAPI parameters; do not assume cursors — there are
  none, so deep paging over changing data can skip/duplicate rows.
- Timeline mutation uses optimistic locking (`expected_version` → `409` on
  stale writes). Other resources are last-write-wins unless their endpoint
  documents otherwise.
- Long operations (render preview/export, analysis) are async: `202` +
  job id, poll progress/status endpoints, download on completion. Job rows
  in the DB are authoritative; a `503` at dispatch means the job was
  created but not queued (production) — surface it, do not silently retry
  in a loop (see RUNBOOK §5.2/§6.3 for operator recovery).

## 9. Client checklist

- [ ] Base URL `https://<host>/api/v1`; handle `detail` string **and** list
      (422) shapes; log `request_id` on errors.
- [ ] Browsers: cookie auth + echo `csrf_token` as `X-CSRF-Token` on
      mutations. Scripts: Bearer token, re-login on `401` (no refresh).
- [ ] Back off on `429`/`503`; send `Idempotency-Key` on upload/export/auto-editor POSTs you may retry; never blind-retry other POSTs.
- [ ] Poll render/analysis jobs at ≥1 s intervals; stop on terminal status.
- [ ] Treat signed URLs, review links, and WS tokens as secrets; short TTLs.
- [ ] Expect `501` for disabled optional AI features and degrade gracefully.
- [ ] Pin behaviour to `/openapi.json` from the deployed build, not to this
      overview, for exact fields.

## 10. Auto pro-editor + template catalog (2026-12-23)

- `POST /projects/{id}/auto-editor` — "bolkar edit" for non-editors:
  `{instruction, media_asset_ids?, duration_seconds?, aspect_ratio?,
  template_slug?, render: preview|export|none}`. Instruction in
  Hindi/Hinglish/English. Returns timeline version, `decisions`
  ("kya-kya kiya"), `missing_requests` (requested shots not verified in
  the assets — never invented), warnings, and a render job id when
  rendering. Mode is labelled: `llm_planner` only when an LLM is
  configured (plan validated against real asset ids), otherwise
  `deterministic_parser` with its scope in `parser_scope`.
- `GET /auto-editor/capabilities` — honest mode/3D/Blender labels.
- `POST /projects/{id}/auto-editor/blender` — real 3D scene render via
  Blender headless; honest `501` when Blender is not installed.
- `GET /templates/catalog?q=&group=&category=&aspect_ratio=` — 200
  built-in ready templates (102 categories (98 x 2 variants + 4 photo-card); business/marketing/travel/personal/3D/Instagram),
  recipe-generated; preview cards are style cards, not rendered
  previews. `GET /templates/catalog/{slug}` for full slots.
- `POST /templates/catalog/{slug}/apply` — one-click apply with the
  user's assets; with `instruction` it runs through the auto-editor.
  Optional `audio_asset_id` (user-uploaded audio) + `beat_sync`
  (defaults on for `ig-beat-sync-*`): cuts snap to detected beats.
  `ig-photo-inside-photo-*` renders a real nested composite with a
  seamless-loop zoom. See `docs/NESTED_ZOOM_BEAT_SYNC.md`.
- 3D here is 3D *effect* animation (parallax/perspective/cube/page
  transitions/3D text). 3D character generation is not in this product;
  it needs an external video model.
