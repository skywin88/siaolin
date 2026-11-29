<!--
Sync Impact Report
- Version change: template -> 1.0.0 (Initial ratification for MeoPhim)
- Modified principles:
  - Replaced template placeholders with MeoPhim Core Principles I-VI
- Added sections:
  - Technical Stack & Infrastructure Constraints
  - Development Workflow & Quality Gates
  - Governance
- Removed sections: None
- Follow-up TODOs: None
-->
# MeoPhim Constitution

## Core Principles

### I. Fail-Open Resilience & High Availability (NON-NEGOTIABLE)
All runtime middleware, rate limiters, cache lookups, and proxy layers MUST degrade gracefully (fail-open) when Redis, external upstreams, or secondary services time out, disconnect, or return `None`. Application code MUST NOT raise unhandled 500 `TypeError` or block API responses on cache misses. Local development via Django `runserver` MUST auto-detect unavailable local Redis and fall back cleanly to `LocMemCache`, and database connections MUST remain compatible with both SQLite (dev) and PostgreSQL via PgBouncer (`USE_PGBOUNCER=true`, `DB_CONN_MAX_AGE=0`) in production.
Rationale: The streaming portal serves high-concurrency read traffic; a transient cache outage or local service absence must never render the catalog or video player unusable.

### II. Zero-Hardcode Domain & Relative Storage Contract
Backend serializers, models, crawlers, storage services, Nginx templates, Cloudflare Workers, and Next.js client bundles MUST NOT hardcode production domain names or static IP addresses inside database records or compiled code. Persistent database fields MUST store relative paths or object keys (e.g., `/px/...`, `/media/uploads/...`), while runtime host, CORS, CSRF, canonical URLs, and CDN bases MUST derive dynamically from `ALLOW_ANY_HOST`, `SITE_DOMAINS`, `NEXT_PUBLIC_SITE_URL`, `NEXT_PUBLIC_CDN_URL`, or the active request host.
Rationale: The platform frequently rotates or attaches multiple domains across staging and production VPS instances without code rewrites or database migrations.

### III. Full-Stack Contract Integrity & Backward Compatibility
Every API endpoint change in `server/core/` MUST preserve or explicitly version the JSON contract consumed by `client/` (`server_groups`, `episodes`, `playback_url`, `_id`/`id`, hero banner fields) and document schema transitions in `contracts/` and `data-model.md` before implementation. Primary keys using UUID `_id` and Django migrations MUST remain clean and deterministic (`makemigrations --check --dry-run` MUST report zero uncaptured changes). Error handlers MUST surface server failures accurately and MUST NOT mask unexpected 500 database errors as `400 Bad Request`.
Rationale: Tight coupling between Django DRF serializers and Next.js SSR/client hydration causes silent UI breakages or skeleton timeouts when field names or error semantics drift.

### IV. Zero-Trust Streaming, SSRF & Input Security
All user-supplied and upstream-crawled URLs (poster, backdrop, teaser video, CTA links, stream targets) MUST pass strict validation blocking unsafe schemes (`javascript:`, `data:`, `vbscript:`, `file:`, `blob:`), protocol-relative URLs (`//`), path traversal (`..`, `\`), and SSRF targets (private/loopback/link-local IP ranges). HLS manifest and segment proxy routes (`/px/hls/m/...`, `/px/hls/s/...`) MUST validate time-bucketed HMAC signatures (`STREAM_SIGNING_SECRET`) and avoid proxying multi-gigabyte video streams through the Django origin when direct/CDN edge delivery is active.
Rationale: Media aggregation from external providers exposes the server to SSRF, XSS injection, hotlinking, and bandwidth exhaustion if untrusted URLs are fetched or rendered unvalidated.

### V. Idempotent Catalog Ingestion & Media Pipeline Safety
Upstream catalog crawlers and sync services (such as KKPhim sync and TMDB enrichment) MUST execute idempotently with composite natural-key deduplication (matching by episode number, slug, audio type, and server node) so repeated sync runs fill missing episodes cleanly without triggering `IntegrityError` duplicates or dropping existing data.
Rationale: Incomplete or non-idempotent ingestion corrupts series episode lists and breaks playback continuity across server switches.

### VI. Test-First Verification & Observability Gates
All bug fixes and new features MUST verify root causes before patching and pass automated verification gates prior to completion: Django system checks, targeted unit/integration test suites (`manage.py test`), and strict TypeScript compilation (`npm --prefix client run type-check` with zero errors). Diagnostic logging MUST remain structured and throttled on degraded dependencies so operators can isolate bottlenecks without log flooding.
Rationale: Automated verification across both Python and TypeScript boundaries catches contract mismatches and regressions before production deployment.

## Technical Stack & Infrastructure Constraints

- **Backend (`server/`)**: Python virtual environment (`server/.venv`), Django (`>=4.2,<5.0`), Django REST Framework (`>=3.15.2`), SimpleJWT, Celery + Redis (`REDIS_CORE_URL` for security/locks/rate-limits, `REDIS_CACHE_URL` for ephemeral LRU cache), SQLite (dev) / PostgreSQL + PgBouncer (prod), Gunicorn via `systemd` (`meophim-backend.service`).
- **Frontend (`client/`)**: Next.js (`^12.3.4`, Pages Router), React (`^17.0.2`), TypeScript, Redux Toolkit, Tailwind CSS, HLS.js (`^1.5.7`). SSR pages MUST enforce bounded API timeouts with graceful fallback UI.
- **Edge & Deployment (`cloudflare/`, `nginx/`, `deploy/`, `scripts/`)**: Cloudflare Worker (`r2-cdn-worker.js`), Nginx reverse proxy with explicit upload size limits (`client_max_body_size 250M`), range support (`proxy_force_ranges on`), and internal SSR/ISR revalidation (`REVALIDATE_SECRET`).
- **Persistent Data Separation**: Production database storage and media uploads reside on dedicated persistent disk paths independent of application source checkouts so deployments remain non-destructive.

## Development Workflow & Quality Gates

- **Spec-Driven Lifecycle**: Non-trivial features and architectural refactors MUST follow the Spec Kit workflow inside `.specify/` and `specs/NNN-<short-name>/`: `/speckit-specify` → `/speckit-clarify` → `/speckit-plan` → `/speckit-tasks` → `/speckit-analyze` → `/speckit-implement` → `/speckit-converge`.
- **Trivial Hotfixes**: Isolated single-line UI or typo fixes MAY bypass full spec generation, provided root-cause verification and test gates still pass.
- **Cross-Artifact Gate**: `/speckit-analyze` MUST report zero `CRITICAL` constitution or contract violations before `/speckit-implement` modifies application code.
- **Mandatory Post-Edit Checks**:
  - `server\.venv\Scripts\python.exe server\manage.py check`
  - `server\.venv\Scripts\python.exe server\manage.py makemigrations --check --dry-run`
  - Relevant `manage.py test core.tests.<module>` suites
  - `npm --prefix client run type-check`

## Governance

This Constitution supersedes ad-hoc conventions across all Spec Kit specifications, plans, tasks, and agent implementations for MeoPhim. Amendments require explicit justification and MUST update `CONSTITUTION_VERSION` using semantic versioning:
- **MAJOR**: Removal or incompatible redefinition of a Core Principle or security/fail-open mandate.
- **MINOR**: Addition of a new Core Principle or material expansion of infrastructure/workflow gates.
- **PATCH**: Clarifications, wording improvements, or non-semantic refinements.

All `/speckit-plan` and `/speckit-analyze` runs MUST audit compliance against Principles I–VI; any intentional exception MUST be explicitly documented and approved in the feature's `plan.md` Complexity Tracking table.

**Version**: 1.0.0 | **Ratified**: 2026-11-28 | **Last Amended**: 2026-11-28
