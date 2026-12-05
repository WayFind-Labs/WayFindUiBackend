# Shelter Backend — Architecture & Context Reference

## Private child image foundation (5 December 2026)

`003_private_media.sql` stores private image metadata separately from reports;
`004_report_only_closures.sql` keeps non-identifying closure references.
Migration 011 adds distinct face, left-hand, and right-hand slots, with one
active image per slot per case. The session-bound upload and filled-slot GET
require the exact server-owned receipt reference. No image bytes are returned
by the slot GET. The local synthetic three-image R2/Neon HTTP route rehearsal
passed; no child image was used.
`ENABLE_PRIVATE_MEDIA_UPLOADS` defaults false. The optional public upload route
requires the current session's committed report snapshot, live case, explicit
privacy acknowledgement, type/byte validation, metadata removal and AES-GCM
encryption before a private S3-compatible put. `X-Admin-Key` authorizes image
readback and deletion. Readback decrypts in memory with no-store headers. No
public retrieval or biometric matching exists. Storage credentials
and the encryption key are not configured in deployment. Found/missing report
closure and registration withdrawal block new uploads and purge linked objects
before deleting child details. See `docs/PRIVATE_MEDIA_DESIGN.md`; backup expiry
and full re-encryption of old assets are still open. A decryption key ring
allows rolling the active key without immediately losing old image access.
Migration 005 and `FaceEmbeddingRepository` store versioned, AES-GCM-encrypted
face vectors separately from report data. The opt-in internal routes require a
dedicated worker key and candidate reads are limited to 20 explicit asset IDs.
Deleting an image deletes its vector transactionally. No worker or public match
is deployed yet. Migration 006 and `services.face_embedding_worker` provide a
durable lease/retry path from an encrypted face image through the isolated model
to vector storage. Face upload creates the job with image metadata when the
biometric flag is enabled. No public match is connected.

## Report-only roadmap foundation (2 December 2026)

The gateway now defines private `MissingChildReportV1` and
`AdvanceChildRegistrationV1` contracts in `schemas/report_intake.py`. The
idempotent `002_report_only_intakes.sql` migration creates separate Neon tables
with unique submission IDs. `POST /api/internal/intake/missing`,
`POST /api/internal/intake/registration`, and private readback require the
configured `X-Internal-Key`; receipts omit contact details. These are backend
foundations for the report-only cards, now enabled in the deployment definitions.
No search or matching occurs on submission. Do not enable the legacy
in-memory guardian API to expose this work. Run `python -m db.migrate` before
using the new endpoints. The cross-service implementation order is in the
agent repository's `docs/POST_MVP_IMPLEMENTATION_PLAN.md`.
On 2 December the migration and an opt-in synthetic Neon test passed for both
report types, duplicate receipt, readback through a new repository instance,
and cleanup. The later agent and browser synthetic flows passed for both
report-only journeys; see the agent repository's current implementation plan.

## Temporary Render deployment

The gateway Docker image is a private Render service started by the agent
repository's `render.yaml`. Startup constructs `AGENT_SERVICE_URL` from the
agent's private `hostport`, runs the idempotent found-report migration against
Neon, then serves Uvicorn on Render's `PORT`. The frontend sends browser API
calls through its same-origin Next.js rewrite. Layerbase remains the shared
Redis provider; Neon remains the durable report store.

**Repository**: `e:\React\Shelter\ShelterAppUiBackend`  
**Architecture Model**: Deterministic-First Hybrid Architecture with Edge Empathetic AI  
**Role**: Core API Gateway, Registry, Temporal Matching Engine, Communication Gateway, and Alerting Service.

For the found-child MVP, the local frontend origin can use either
`http://localhost:3000` or `http://127.0.0.1:3000`; the gateway CORS setting
must match the browser origin exactly. The deferred guardian routes are not
part of the active found-child intake.
Message and deferred image routes reject expired gateway sessions with HTTP
410 before agent/storage work. Session touch only extends a key that exists,
using one atomic Redis operation, so an old token cannot revive an expired
session.
The authenticated session snapshot route returns only the agent's minimal
current follow-up, review or committed receipt after checking the owning token
and live gateway session. `optional_field` and `draft_id` pass through the
gateway so the frontend can offer Skip and Clear draft without guessing from
reply text.
The owner reports irregular sole-admin review and no guaranteed response time.
The public report/data contact is `contact@wayfind.com`; no automated report
delivery to authorities or public contact-form backend exists.
The synthetic live found-flow contract covers progressive optional intake,
explicit unknown responses, draft/receipt snapshots and durable readback.
Current public conversational scope is English-only; Urdu and Roman Urdu are
deferred until a later evaluated language rollout.

---

## 1. What Is This Repository?

`ShelterAppUiBackend` is the authoritative core backend for the Wayfind platform. It manages:

- **Guardian Pre-Registration & 1-Click SOS Broadcast**: Parents pre-register children (`REGISTERED_SAFE`). Tapping **1-Click SOS** transitions the record to `REPORTED_MISSING` and broadcasts an active emergency search beacon.
- **Temporal Time-Window Search (Zero DB-Wide Scans)**: Evaluates incoming reports only against active records within a temporal buffer $[\text{Lost Time} - \text{buffer}] \to [\text{Now}]$, avoiding expensive full-database scans.
- **Two-Phase Progressive Notification Pipeline**:
  - *Phase 1 (Immediate Acknowledgment)*: Notifies guardian that a potential match has been detected and is under priority verification.
  - *Phase 2 (Verified Match & Direction)*: Directs guardian to verified shelter location or opens a secure communication gateway.
- **Finder-Guardian Communication Gateway**: Provides masked VoIP/SMS bridging (via Twilio Voice/SMS proxy) or verified contact exchange between citizen finders and verified guardians.
- **Empathetic Crisis & De-escalation Companion**: Optional conversational edge adapter for trauma-informed calming, reassurance, and immediate safety checklists during emergency intake.
- **Human-in-the-Loop (HITL) Staff Verification**: Queue for authorized shelter/child protection staff to inspect side-by-side evidence before releasing private contact channels.

---

## 2. Core System Architecture

```text
┌─────────────────────────────────────────────────────────────────────────────┐
│                           Next.js PWA Client                                │
│                             (ShelterApp ui)                                 │
│                                                                             │
│  [1-Click SOS Beacon]   [Structured Search Form]   [Crisis Support Bot]     │
└──────────────────────────────────────┬──────────────────────────────────────┘
                                       │
                                       │ HTTPS REST & WebSockets/SSE
                                       ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                          ShelterAppUiBackend                                │
│                              (FastAPI)                                      │
│                                                                             │
│  ┌──────────────────────────┐  ┌──────────────────────────────────────────┐ │
│  │ Guardian Registry & SOS  │  │ Temporal Buffer Engine (Time Windowing)  │ │
│  └──────────────────────────┘  └──────────────────────────────────────────┘ │
│  ┌──────────────────────────┐  ┌──────────────────────────────────────────┐ │
│  │ Communication Gateway    │  │ Deterministic Dynamic Query Builder      │ │
│  │ (Masked VoIP/SMS Bridge) │  │ (Null-Pruned SQL & Range Scorer)         │ │
│  └──────────────────────────┘  └──────────────────────────────────────────┘ │
│  ┌──────────────────────────┐  ┌──────────────────────────────────────────┐ │
│  │ Empathetic Crisis LLM    │  │ Staff Review Queue & HITL Approvals      │ │
│  │ (De-escalation Adapter)  │  │                                          │ │
│  └──────────────────────────┘  └──────────────────────────────────────────┘ │
└──────────────────────────────────────┬──────────────────────────────────────┘
                                       │
                   ┌───────────────────┴───────────────────┐
                   ▼                                       ▼
    ┌─────────────────────────────┐         ┌─────────────────────────────────┐
    │   PostgreSQL 16 + PostGIS   │         │    Encrypted Object Storage     │
    │   • Guardians & Children    │         │    (S3 / MinIO)                 │
    │   • Active SOS Missing Beacons│       │    • Pre-Registered Photos      │
    │   • Found Child Reports     │         │    • Intake Evidence Photos     │
    └─────────────────────────────┘         └─────────────────────────────────┘
                   │
                   ▼ (Top 3-5 Shortlisted Candidates Only)
    ┌─────────────────────────────────────────────────────────────────────────┐
    │                Cascaded Biometric Face Matcher (InsightFace)            │
    └─────────────────────────────────────────────────────────────────────────┘
```

---

## 3. End-to-End Workflows

### A. Guardian Pre-Registration & SOS Activation
1. **Pre-Registration:** Guardian registers child $\to$ Stored as `REGISTERED_SAFE`. Safe children are strictly excluded from missing search queries.
2. **1-Click SOS Beacon:** Guardian taps SOS $\to$ Enters approximate last-seen time (e.g. *"today at 2:00 PM"*) $\to$ Status flips to `REPORTED_MISSING` $\to$ Broadcasts `child.sos.activated.v1`.
3. **Temporal Window Search:** The search engine immediately queries found-child reports and shelter intake logs created between $[\text{Lost Time} - 2\text{ hours}]$ and $[\text{Current Time}]$.

### B. Found Child Report & Progressive Notification
1. A citizen or shelter reports a found child with attributes and location.
2. The engine evaluates active `REPORTED_MISSING` records within the temporal window.
3. If a high-confidence match is detected:
   - **Phase 1 Notification:** Guardian receives immediate SMS/Push: *"We have detected a potential match for [Child Name] at [Area]. Our team is verifying details now. We will send you an update shortly."*
   - **Staff Verification (HITL):** Shelter staff approves match in `/admin/review`.
   - **Phase 2 Notification & Gateway:**
     - *If at an authorized shelter:* Guardian receives official shelter address, reception desk number, and case passkey.
     - *If with a citizen finder:* System creates a masked communication bridge and instructs finder: *"The parents of [Child Name] have been alerted and are connecting now. Please stay in a safe, well-lit location."*

### C. Empathetic De-escalation AI Companion
- Accessible via chat for distraught parents or witnesses.
- Delivers steady reassurance, breathing pauses, and actionable immediate safety steps (e.g., alert store security, check nearby water bodies).
- Gathers missing clothing and location details smoothly in the background and submits them to the deterministic search engine.

---

## 4. Mandatory Development & Operational Guardrails

1. **Git Push & Commit Discipline:**
   - Always stage, commit, and `git push` to remote (`origin`) after completing any meaningful coding, writing, refactoring, or database/API work.
   - Commit messages must follow Conventional Commits formatting (`feat:`, `fix:`, `refactor:`, `docs:`, etc.) and be clearly descriptive of what changed.
2. **Context Synchronization:**
   - When introducing changes to backend architecture, database schemas, temporal matching logic, communication bridges, or API endpoints, immediately update [`skills/context.md`](file:///e:/React/Shelter/ShelterAppUiBackend/skills/context.md) and [`README.md`](file:///e:/React/Shelter/ShelterAppUiBackend/README.md) to keep documentation in sync.

# Found-child persistence contract

The gateway report repository requires `DATABASE_URL` for submissions. It
accepts `FoundChildIntakeV1` with canonical age, location, circumstances and
reporter fields; unknown request fields are rejected. PostgreSQL is the
source of recorded references and idempotency by `submission_id`. The public
child and case routes are feature gated by default.
The report write route is `/api/internal/children/found` and requires the
shared `X-Internal-Key` configured as `SHELTER_BACKEND_API_KEY`.
The default development value is rejected by the report endpoint.
The gateway readiness endpoint tests database and the authenticated agent
`/ready` route with the shared internal key. Agent readiness covers model
configuration, Redis and MCP SSE; `/health` is process liveness only.
Readiness also pings Redis and rejects memory mode for live intake.
Layerbase managed Redis over TLS is the local MVP shared state provider.
Gateway session hashes use `wayfind:session:` and agent state strings use
`wayfind:agent-state:`. A synthetic live two-turn namespace contract passed;
credentials remain in ignored local environment files.
Message turns use `wayfind:turn:{session_id}` Redis locks with a local demo
lock; overlap returns 409 and Redis errors return 503.
Session creation and messages are rate limited by caller address as well as
per session. Enabled API write bodies are bounded before parsing and form
payloads have a separate size bound. Configured Redis failures now propagate;
local-memory fallback is limited to explicitly configured demo mode.
Rate-limit Redis commands retry a transient provider error once; a persistent
error remains a 503 and cannot silently switch to process memory.
Schema setup is explicit via `python -m db.migrate`; report requests do not
create database tables. Readiness requires the migrated table.
The sole MVP admin can list reports with `ADMIN_API_KEY` and close a case after
relocation/reunification; closure deletes the child report in a transaction and
keeps only reference, outcome and time in `found_report_closures`.
The gateway event schema passes through the committed report timestamp.
Agent and gateway `FoundChildIntakeV1` age/height bounds agree; the server
sets `received_at` on insert and preserves the remaining accepted fields.
The intake schema requires the finder's full name and a valid phone number
before persistence. The format permits international numbers; no country is
inferred. The sole-admin readback can access these private fields for a later
verified handover, while public receipts expose only reference and time.
Private candidate lookup uses the durable PostgreSQL missing and found report
tables. It is default-off behind `ENABLE_CANDIDATE_RETRIEVAL`, requires the
internal service key, validates an active missing report, and pages active
found reports by submitted time and reference. It projects only child details;
reporter/guardian contacts and advance registrations never enter the response.
Migration 007 indexes active found report pages. This is retrieval input only,
not a match claim or public search result.
Cloudflare R2 bucket `wayfind` is selected for private ciphertext objects.
The adapter separates the account endpoint from bucket name, uses `auto`
region/path-style addressing, and rejects an R2 endpoint with `/wayfind` in
the URL. Ignored local `.env` has endpoint, bucket, and a generated AES key/key
ID plus R2 Access Key ID and Secret Access Key. A synthetic live ciphertext
upload/readback/decryption/deletion passed; the former `r2.dev` URL denied
the known object with HTTP 401. Deployment secret setup, provider backup
expiry, and browser upload verification remain open; upload flags are off.
An opt-in end-to-end worker rehearsal passed with OpenCV's adult sample, real
encrypted R2 storage, Neon queue/vector tables, and the local isolated face
model HTTP service. It cleaned up synthetic media/report data. This does not
validate child matching, deployment resources, or process supervision;
biometric and upload flags remain off.
With image/embedding flags enabled, readiness queries active image key IDs and
requires a valid current or old-ring key for each. This detects missing key
material before serving traffic but does not perform re-encryption or prove
provider backup expiry.
The gated HTTP media routes passed an opt-in synthetic R2/Neon rehearsal:
acknowledgement required, admin-only no-store readback, and deletion. It used
an injected test session receipt; the real browser/session path is still open.
An opt-in synthetic R2/Neon retry test confirmed a failed model call leaves
a delayed pending job that a fresh worker instance can finish. It did not
measure deployed memory, throughput or process supervision.
The internal evaluation endpoint accepts at most 20 distinct active found
references for one active missing report. `triage-v1` scores age, clothing,
identifying features, location and time as separate support/conflict/unavailable
signals; unknown values add no confidence. Optional same-model face vectors are
compared only for shortlisted cases and surfaced as uncalibrated cosine. No
automatic identity or handover decision is made. Migration 008 stores only
contact-free evidence and pending review state, deleting it with case closure.
The admin-only match review routes are gated with candidate retrieval and
`ADMIN_API_KEY`. A pending evidence pair can be dismissed or labeled potential;
the decision is atomic and audited in migration 009. Reviewed pairs cannot be
silently rescored. No review response releases contact details or declares
identity verified. Case closure cascades evidence and audit deletion.
The sole admin can list active missing-child and advance-registration intakes
by reference and timestamp, then read a selected private record through
`/api/admin/intake/{kind}/{reference}` with `ADMIN_API_KEY`. The list excludes
reporter contact; detail is private. There is no public intake search.
Migration 010 adds a non-identifying status event stream for found, missing and
advance-registration records. Database triggers capture new submissions,
status transitions and removals. Existing rows receive a baseline event.
The admin-only `/api/admin/cases/{kind}/{reference}/history` route exposes
only status and time, not report details or contact information.
The offline `scripts.evaluate_matching` tool computes recall at k and mean
reciprocal rank over reviewed labeled candidate pools using `triage-v1` text
evidence. It does not tune thresholds or claim child-specific accuracy. No
reviewed real-world evaluation set is present in the repository.
