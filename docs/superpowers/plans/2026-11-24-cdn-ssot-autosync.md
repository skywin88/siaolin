# Dynamic Single CDN, 2-Tier Server/Audio SSOT & 2-Stream Auto-Sync Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or parallel multi-agent orchestration to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Consolidate 100% of static assets, fonts, images, and HLS streams behind a single configurable CDN (`NEXT_PUBLIC_CDN_URL`), enforce strict 2-tier Admin Server (`Server 1 VIP`) vs Audio Track (`Vietsub` / `Lồng Tiếng` / `Thuyết Minh`) SSOT without `Server #2 EMBED`, and deploy a 2-stream continuous auto-sync crawler with smart per-audio upsert and instant Next.js cache revalidation.

**Architecture:**
1. **Dynamic CDN Layer (`client/lib/cdn.ts` + `server/core/services/cdn_rewriter.py` + `cdn_proxy_views.py` + `nginx/cdn.meophim.com.conf`)**: Database stores only raw source URLs or relative paths. Outgoing responses and frontend helpers rewrite external images to deterministic opaque paths (`/px/i/p1/...`, `/px/i/t1/...`, `/px/i/n1/...`, `/px/i/c2/...`, `/px/i/ext/<sig>/<b64>`) and `DIRECT_HLS` streams to deterministic HMAC-signed manifests/segments (`/px/hls/m/<token>.m3u8`, `/px/hls/s/<token>.ts`) prefixed by `NEXT_PUBLIC_CDN_URL` (overridable via Admin `SystemSetting('cdn_base_url')`). Fonts (`Be Vietnam Pro`, `Playfair Display`) are self-hosted in `client/public/fonts/*.woff2`, `assetPrefix` is bound to `NEXT_PUBLIC_CDN_URL`, and YouTube/3rd-party iframes are removed from Hero & Watch flows.
2. **2-Tier Server vs Audio SSOT (`server/core/serializers.py` + `client/pages/movie/[id].tsx` + `WatchStageDesktop.tsx`)**: Remove unconditional `clean_embeds` `Server #2 EMBED` synthesis and fake 4-node seed fallback. Tier 1 renders exclusively active Admin `ServerNode` records sorted by `priority`; `watch_server_notice` auto-hides when `activeServers.length <= 1`. Tier 2 renders strictly normalized `audio_type` tabs (`Vietsub`, `Lồng Tiếng`, `Thuyết Minh`) with exact per-track episode counts, never `MeoPhim VIP #1`.
3. **2-Stream Auto-Sync & Composite Upsert (`server/core/models/movies.py` + `kkphim_sync_service.py` + `tasks.py` + `resync_active_servers.py`)**: Migrate `EpisodeServer` & `Episode` to include `server_node` and `audio_type` (`is_manual` default fixed to `False`) with unique constraint `(movie, server_node, audio_type, season, slug)`. Crawl exclusively active Admin servers, compare `source_modified_at` + per-audio episode counts, run Stream 1 (5–10m fast feed) & Stream 2 (90m ongoing/incomplete sweeper) under Redis mutex lock with `CrawlLog` tracking, scrub legacy `nguonc` URLs, and trigger `POST /api/revalidate` + versioned Redis cache invalidation on commit.

**Tech Stack:** Next.js 12.3 (React 17, TypeScript, Tailwind CSS), Django 5/6 + DRF, PostgreSQL 15 / SQLite WAL, Redis, Celery Beat, Nginx 1.25 Reverse Proxy.

## Global Constraints

- Never store `https://cdn.meophim.com` in the database; rewrite dynamically at runtime via `NEXT_PUBLIC_CDN_URL` / `cdn_base_url`.
- Preserve existing dark-mode UI/UX aesthetic (`#07070B`, `#FF5500` accents) and protect all existing database records during migrations.
- Next.js is `^12.3.4` (`next/font` unavailable) — self-host `.woff2` fonts in `client/public/fonts/` with `@font-face` (`font-display: swap`).
- Browser DevTools `Sources` tab must not expose `phimimg.com`, `img.nguonc.com`, `image.tmdb.org`, `cdn2.tuoitre.vn`, `fonts.gstatic.com`, or `youtube.com` iframes.

## Review Focus

- `NEXT_PUBLIC_CDN_URL` unset/empty in local dev must degrade cleanly to same-origin `/px/...`, `/fonts/...`, `/branding/...` without double slashes or broken URLs.
- Open-proxy / SSRF abuse on `/px/i/...` and `/px/hls/...` must be blocked via domain whitelist + HMAC signature + `ssrf_safe_fetch` + SVG blocking.
- Existing `Episode` rows with legacy `is_manual=True` default or duplicate `(movie, season, slug)` across audio names must migrate cleanly without `IntegrityError`.
- Admin toggling `Server 1` off or editing its badge/name must NOT be overwritten by `ServerNode.ensure_server_1()` during background crawls.
- Next.js `/api/revalidate` called for SSR routes (`/phimhay`, `/movie/[slug]`) must not return 500 when `res.revalidate()` only applies to static routes (`/`); combine with Redis cache busting.

---

### Task 1: Backend Schema Migration, 2-Tier Server/Audio SSOT & CDN Proxy Views

**Files:**
- Modify: `server/core/models/crawler.py`
- Modify: `server/core/models/movies.py`
- Create: `server/core/migrations/0042_episode_audio_type_server_node_and_cleanup.py`
- Create: `server/core/services/cdn_rewriter.py`
- Create: `server/core/views/cdn_proxy_views.py`
- Modify: `server/core/urls/v1_stream_urls.py`, `server/server/urls.py`, `server/server/urls_edge.py`, `server/server/urls_core.py`
- Modify: `server/core/serializers.py`, `server/core/views/movie_views.py`, `server/core/views/hero_banner_views.py`, `server/core/views/site_config_views.py`, `server/core/write_serializers.py`

- [ ] **Step 1:** Fix `ServerNode.ensure_server_1()` so it never overwrites Admin edits on existing `server-1` rows; fix `Episode.is_manual` default to `False`; add `Movie.source_modified_at`, `EpisodeServer.audio_type`, `Episode.server_node`, `Episode.audio_type`, and composite unique constraint `(movie, server_node, audio_type, season, slug)` via safe backfill migration.
- [ ] **Step 2:** Create `cdn_rewriter.py` (`normalize_audio_type`, `get_cdn_base_url`, `rewrite_image_to_cdn`, `build_deterministic_hls_manifest_url`, `build_deterministic_hls_segment_url`) and `cdn_proxy_views.py` (`/px/i/<alias>/<path>`, `/px/i/ext/<sig>/<b64>`, `/px/hls/m/<token>.m3u8`, `/px/hls/s/<token>.ts`) with strict domain whitelist & SSRF protection.
- [ ] **Step 3:** Refactor `serializers.py` & `movie_views.py` to remove `Server #2 EMBED` synthesis, remove 4-node fake seed fallback, normalize all audio groups to `Vietsub` / `Lồng Tiếng` / `Thuyết Minh` (eliminating `MeoPhim VIP #1`), preserve pure `ServerNode` names/badges on Tier 1, strip YouTube auto-trailers from `hero_banner_views.py`, and rewrite image/stream URLs through `cdn_rewriter`.

---

### Task 2: Continuous 2-Stream Auto-Sync Crawler, Smart Upsert, Revalidation & Resync Script

**Files:**
- Modify: `server/core/services/kkphim_sync_service.py`
- Create: `server/core/services/revalidation_service.py`
- Modify: `server/core/tasks.py`, `server/server/settings/base.py`, `server/core/apps.py`, `server/core/views/admin_suite_views.py`
- Create: `server/core/management/commands/run_auto_sync.py`
- Create: `server/core/management/commands/resync_active_servers.py`
- Test: `server/core/tests/test_cdn_ssot_autosync.py`

- [ ] **Step 1:** Upgrade `kkphim_sync_service.py` to read only active Admin `ServerNode`s, scrub legacy `nguonc.com`/`streamc.xyz` URLs from all movie image fields, parse `modified.time` into `source_modified_at`, and perform per-`(movie, server_node, audio_type, season, slug)` smart upsert without skipping movies whose `Lồng Tiếng`/`Thuyết Minh` tracks gained episodes.
- [ ] **Step 2:** Implement Redis/cache mutex lock + `CrawlLog` persistence for Stream 1 (`auto_sync_fast_feed_task`, every 5m, pages 1–3) and Stream 2 (`auto_sync_ongoing_sweep_task`, every 90m, sweeping `ongoing` / `INCOMPLETE` / `current < total` movies), plus fallback thread execution for Admin manual "Đồng bộ ngay" when Celery broker is offline.
- [ ] **Step 3:** Implement `revalidation_service.py` (`trigger_nextjs_revalidation`) + canonical `invalidate_movie_caches` inside `transaction.on_commit`, and build `resync_active_servers` management command + Admin endpoint to clean `nguonc` remnants and resync ongoing movies from active `https://phimapi.com`.
- [ ] **Step 4:** Write and run unit/integration tests in `server/core/tests/test_cdn_ssot_autosync.py`.

---

### Task 3: Frontend Dynamic CDN (`lib/cdn.ts`), Self-Hosted Fonts, Clean Sources & 2-Tier Watch UI

**Files:**
- Create: `client/lib/cdn.ts`
- Create: `client/public/fonts/*.woff2`
- Modify: `client/next.config.js`, `client/pages/_document.tsx`, `client/styles/global.css`
- Modify: `client/utils/index.ts`, `client/utils/SiteConfigContext.tsx`, `client/utils/heroMedia.ts`, `client/utils/heroVideo.ts`
- Modify: `client/components/movie/HeroVideoPlayer.tsx`, `client/components/movie/TopMovie.tsx`, `client/hooks/useAdaptiveVideoSource.ts`, `client/components/movie/MeoPhimCinemaPlayer.tsx`, `client/components/movie/MovieCard.tsx`
- Modify: `client/pages/movie/[id].tsx`, `client/components/movie/WatchStageDesktop.tsx`, `client/components/movie/WatchStageMobile.tsx`
- Modify: `client/components/admin/SettingsModule.tsx`, `client/components/admin/MediaModule.tsx`, `client/pages/api/revalidate.ts`

- [ ] **Step 1:** Create `client/lib/cdn.ts` (`getCdnBaseUrl`, `cdnAssetUrl`, `cdnImageUrl`, `cdnStreamUrl`), configure dynamic `assetPrefix` + `/px/:path*` rewrite + clean CSP in `client/next.config.js`, self-host `Be Vietnam Pro` & `Playfair Display` `.woff2` in `client/public/fonts/` + `@font-face` in `global.css`, and remove Google Fonts & YouTube `<link>` tags from `_document.tsx`.
- [ ] **Step 2:** Route all image/branding/avatar/TMDB `srcSet` helpers through `client/lib/cdn.ts`, disable YouTube iframe & `iframe_api` injection in Hero & Watch components, and update `/api/revalidate.ts` to handle both static and SSR revalidation notifications cleanly.
- [ ] **Step 3:** Refactor `client/pages/movie/[id].tsx`, `WatchStageDesktop.tsx`, and `WatchStageMobile.tsx` into strict 2-Tier UI: Tier 1 shows only active Admin servers (`Server 1 VIP`) and hides `watchServerNotice` when `activeEpisodeServers.length <= 1`; Tier 2 ("Danh sách tập") shows only normalized audio tabs (`Vietsub`, `Lồng Tiếng`, `Thuyết Minh`) with exact episode counts; add CDN & Auto-Sync Stream 1/Stream 2/Resync controls in Admin `SettingsModule.tsx` & `MediaModule.tsx`.

---

### Task 4: Nginx CDN Reverse Proxy & Docker Compose Integration

**Files:**
- Create: `nginx/cdn.meophim.com.conf`
- Modify: `nginx/nginx.conf`, `docker-compose.yml`, `.env.example`, `client/.env.example`

- [ ] **Step 1:** Create `nginx/cdn.meophim.com.conf` (and update `nginx/nginx.conf`) with `proxy_cache_path` for `/px/i/*` (direct upstream SSL image proxy for `phimimg.com`, `image.tmdb.org`, `img.nguonc.com`, `cdn2.tuoitre.vn`, `images.unsplash.com` + backend fallback) and `/px/hls/*` (manifest 15s + segment 24h cache, CORS headers, no API rate-limit throttling), plus `/_next/static/`, `/fonts/`, `/branding/`, `/media/` with `Access-Control-Allow-Origin` and `immutable` caching.
- [ ] **Step 2:** Wire `NEXT_PUBLIC_CDN_URL`, `FRONTEND_INTERNAL_URL`, `REVALIDATE_SECRET`, `celery_beat`, and Nginx cache volumes in `docker-compose.yml` and `.env.example`.
