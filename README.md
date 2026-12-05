# WayFind UI Backend

## Private three-photo upload (opt-in)

`ENABLE_PRIVATE_MEDIA_UPLOADS=false` keeps the report-bound face, left-hand,
and right-hand image route unavailable. When explicitly enabled with a private S3-compatible
bucket and encryption key, it strips image metadata, encrypts bytes before
object storage, and stores only private metadata in Neon. Admin-key readback
decrypts in memory with caching disabled. Found/missing closure and registration
withdrawal purge linked images before removing child details, and wait if
object cleanup fails. See
[`docs/PRIVATE_MEDIA_DESIGN.md`](docs/PRIVATE_MEDIA_DESIGN.md) for the required
acknowledgement, access and deletion boundaries. Migration 011 permits three
distinct slots and enforces one active image per slot. The session-bound GET
route returns only filled slots so the receipt can resume after refresh. The
upload request must include the exact committed case reference. The matching
and embedding flags remain separate and off for this image-only flow.
An active key ID and optional JSON `MEDIA_DECRYPTION_KEYS` ring allow new
uploads to use a rotated key while old assets remain readable.
`ENABLE_BIOMETRIC_EMBEDDINGS=false` separately gates encrypted face-vector
storage and private candidate-limited readback. The dedicated worker key is
required when enabled. A separate durable `services.face_embedding_worker`
process is implemented but not deployed; it needs private S3 and model-service
configuration for a live end-to-end test.

## Render container

The root `Dockerfile` serves this gateway as a private service in the agent
repository's `render.yaml` Blueprint. At startup it reads Render's internal
`AGENT_HOSTPORT`, applies the idempotent PostgreSQL report migrations,
then starts Uvicorn on `0.0.0.0:$PORT`. Provide `DATABASE_URL` for Neon and
`REDIS_URL` for Layerbase as Render secrets. The Blueprint generates the JWT,
admin, and shared internal API keys. Next.js proxies browser `/api/*` calls to
this service, so no browser CORS origin is needed.

Public FastAPI gateway between the WayFind Next.js PWA and the internal
WayFindMCPClient agent service.

## Architecture

```text
Next.js PWA -- HTTPS/SSE --> this gateway -- internal HTTP --> WayFindMCPClient
                                  |
                                  +-- sessions, JWT auth, validation, rate limits
                                  +-- image intake and event streaming
```

The browser communicates only with this service. AI, LangGraph, MCP
orchestration, and database access remain inside `WayFindMCPClient`.

## Development setup

Requirements: Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```powershell
Copy-Item .env.example .env
uv sync
uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8001
```

The API will be available at `http://localhost:8001`. Redis and the internal
agent service must be running before the session and message endpoints are
used.
Local CORS allows both `http://localhost:3000` and `http://127.0.0.1:3000`.
Set `CORS_ORIGINS` to the deployed frontend origin before public deployment.

## Project guidance

Architecture boundaries and API contracts are documented in
`skills/context.md`. The phased delivery checklist is in
`skills/implementation_plan.md`.
# Found-child storage

Found-child intake uses `DATABASE_URL` and returns a reference only after the
PostgreSQL insert succeeds. The `FoundChildIntakeV1` request rejects unknown
fields and now requires the finder's full name and phone number. Phone
validation accepts international digits with common separators, without
assuming a launch country. Contact stays in the private report readback and
does not appear in the public receipt. A missing or invalid contact is a 422
request and cannot create a report. The public child routes remain disabled by default; the internal
submission path must be configured and verified before live intake. Database
connect and command timeouts are bounded. A synthetic live Neon insert,
readback, idempotency and cleanup rehearsal has passed.
Layerbase Redis rate-limit commands retry one transient Redis error after a
short delay. Persistent errors still fail closed with 503 and never switch to
in-memory counts.

The agent submits to `POST /api/internal/children/found` with the shared
`X-Internal-Key`. Public child and case routes remain disabled by default.
The documented default service key is refused for report writes.
`/ready` checks nondefault credentials, database connectivity and the agent's
authenticated readiness endpoint with bounded timeouts; `/health` is liveness
only. The agent readiness check covers model configuration, Redis and MCP SSE.
Readiness also requires shared Redis reachability; memory mode is demo only.
The local MVP shared Redis provider is Layerbase managed Redis over TLS.
Its credential lives only in ignored `.env` files. Gateway sessions are hashes
under `wayfind:session:`; agent state is stored separately under
`wayfind:agent-state:`. `RUN_LIVE_REDIS=1` enables the synthetic shared-state
contract test when both checkouts are present.
The opt-in live found-flow test answers optional follow-ups with explicit
unknown statuses before confirming a partial report, then verifies draft and
receipt snapshots through the gateway.
The conversational MVP is English-only; Urdu and Roman Urdu are future language
rollout work rather than current gateway or agent support claims.
The message route holds a per-session turn lock while calling the agent.
Concurrent turns receive HTTP 409; a Redis outage returns HTTP 503.
An expired session receives HTTP 410 before an agent turn; Redis touch is
atomic and cannot recreate an expired gateway session.
`GET /api/sessions/{id}/snapshot` requires the matching bearer token and a
live gateway session, then returns the agent's minimal review, follow-up or
receipt event for browser refresh. Optional follow-ups carry `optional_field`
and `draft_id`. The route does not expose raw conversation or agent state.
Session creation and messages have caller-address rate limits in addition to
the per-session message limit. Enabled API writes are bounded before parsing;
structured form data is also bounded. Configured Redis errors fail closed
instead of switching session or rate-limit state to local memory. Configure
trusted proxy headers at deployment so the caller address is accurate.
Apply `python -m db.migrate` before starting the gateway. The migrations are
idempotent and create the found-report table plus private missing-child report
and advance-registration tables. The new report-only internal endpoints require
`X-Internal-Key`; their public journeys are still under development. Readiness
returns 503 until the table exists. For MVP operations, the project owner is
the sole reviewer; reports remain until the child is relocated or reunited.
The proposed one-month recent-case search store is deferred with matching.
The selected private object store is Cloudflare R2 bucket `wayfind`. Configure
its account endpoint without a bucket path plus `MEDIA_S3_BUCKET=wayfind`;
the adapter uses R2 region `auto` and path-style requests. Local ignored `.env`
has the endpoint, bucket, generated encryption key, and R2 credentials. A
synthetic encrypted upload/readback/deletion passed; the former public URL
denied the known object. Uploads stay disabled pending provider backup expiry,
deployment secrets, and full browser flow checks. See `docs/PRIVATE_MEDIA_DESIGN.md`.
An opt-in adult-sample rehearsal also completed R2 ciphertext → Neon queued
worker → local private face model → encrypted vector, with cleanup. Child
quality, deployed process supervision, memory and throughput remain unverified;
biometric flags stay off.
When image services are enabled, readiness rejects missing or malformed keys
needed by active image assets, preventing accidental early old-key retirement.
An opt-in synthetic HTTP route check passed against R2 and Neon for
acknowledged upload, admin-only readback and deletion. It used an injected
synthetic session receipt, so visible browser behavior remains to be checked.
The retry path also passed a synthetic R2/Neon test: an HTTP model failure
left a delayed pending job, and a fresh worker instance completed it. Process
supervision and resource use in a deployed container remain open.
Private candidate retrieval now reads active missing and found reports from
PostgreSQL through `GET /api/internal/matching/missing/{reference}/found-candidates`.
It requires `X-Internal-Key` and `ENABLE_CANDIDATE_RETRIEVAL=true`; the default
is off. Pages use a stable timestamp/reference cursor and return only child
descriptors, never reporter contacts. Advance registrations are excluded until
an authorized missing report exists. Migration 007 adds the active-page index.
The legacy public in-memory search route remains disabled.
`POST /api/internal/matching/missing/{reference}/evaluate` evaluates 1–20
explicit active found references with deterministic age, clothing, identifying
feature, place and time signals. It stores contact-free evidence in migration
008 with `pending` human review. Absent attributes contribute zero support and
zero conflict. If the biometric embedding flag is enabled, only the selected
pair's available face vectors are compared; raw cosine is labeled uncalibrated,
never an identity decision or confidence percentage. The route is private and
off by default with candidate retrieval. Closure cascades delete evaluations.
The same feature flag exposes admin-only `GET /api/admin/matches` for pending
or reviewed evidence and `POST /api/admin/matches/{missing}/{found}/triage-v1/decision`.
An admin can dismiss a candidate or mark it potential. Migration 009 records
the review decision in a private audit table. Neither status verifies a
guardian, releases contacts, notifies a reporter, or claims reunification.
Set a private `ADMIN_API_KEY` for the sole MVP reviewer. `GET /api/admin/reports`
requires `X-Admin-Key` and returns stored reports. To close a case after
relocation or reunification, send `DELETE /api/admin/reports/{reference}` with
the same header and JSON `{"outcome":"relocated"}` or `{"outcome":"reunited"}`.
The sole MVP administrator reviews reports irregularly, without a guaranteed
monitoring or response time. Public report, complaint and data requests go to
`contact@wayfind.com`; this address is an operational contact, not an automated
notification or response integration.
With `ADMIN_API_KEY`, the sole reviewer can list active missing reports at
`GET /api/admin/intake/missing` and advance registrations at
`GET /api/admin/intake/registration`. The list contains references and status,
while `GET /api/admin/intake/{kind}/{reference}` returns full private details.
These routes must never be used from a public browser or with a client-side key.
Migration 010 records non-identifying status changes for found, missing and
advance-registration cases, including closure/removal. Admin-only
`GET /api/admin/cases/{kind}/{reference}/history` returns that sequence without
child or reporter details. Existing active records receive a current-state
baseline only; their earlier history is not inferred.
For offline ranking checks, run `python -m scripts.evaluate_matching <dataset.json>
--k 5` from this repository. The dataset is a list of groups with
`missing_child`, `found_candidates` (each a `case_reference` and `child`), and
`relevant_found_references` supplied by a reviewer. It reports recall at k and
mean reciprocal rank, without exporting report contents. Synthetic tests prove
the metric detects a missed top-ranked pair; no real reviewed dataset or
child-specific accuracy claim exists yet.
The child report is deleted and a non-identifying closure record remains.
The `submission_complete` event schema accepts the committed `submitted_at`
timestamp from the agent for the public receipt.
The live synthetic contract test round-trips a fully populated agent payload
through the gateway schema and Neon storage, including server `received_at`.
