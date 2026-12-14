# ClipForge: spec gap analysis (2026-12-14)

What already exists on `main`, checked against the master spec, and the plan for each stage. The spec is being
built on top of the working app in stages, one PR per stage, never pushed straight to `main` (main is what every
install updates from).

## Decisions taken
- **Frontend**: rebuild in React + TypeScript + Vite + Tailwind + Lucide. The built files are committed to the repo
  so the in-app updater keeps working on Macs without Node. (Lachie, 2026-12-14)
- **Link ingestion (yt-dlp / stream-first)**: awaiting Lachie's decision. The spec forbids extracting playback URLs
  from watch pages, which is how link import works today.
- **Layout**: the spec's `backend/ frontend/` split is not adopted for the Python code yet. The updater copies the
  new tree over the old one and never deletes files, so moving every module would leave stale copies on installs.
  The React app goes in `frontend/` (source) and builds into `static/`.

## Status by area

| Spec area | Exists today | Gap |
|---|---|---|
| Backend (FastAPI, SQLite) | Yes, raw sqlite3 + `ALTER TABLE` patching | Added numbered migrations (`schema.py`). SQLAlchemy not adopted: rewriting 8k lines of working SQL for it adds risk without a user-visible gain. |
| APScheduler, WebSockets | Own thread loop in `monitor.py`; dashboard polls | Live updates over WebSocket planned with the React rebuild. |
| Creator management | Add/remove/pause, Kick/Twitch/YouTube, daily scan | Live status, profile image, latest uploads view in the new UI. |
| **Permission records** | One tick box + note per creator | **Done in Stage 1 PR**: records with basis, source, evidence, dates, platforms, editing, campaigns; expiry alerts; enforced on processing and publishing. |
| Secrets at rest | Tokens and client secrets in plain text in SQLite | **Done in Stage 1 PR**: encrypted with a local key (`data/secret.key`); existing values migrated in place, so current YouTube/TikTok connections keep working. |
| Scout (official APIs) | Twitch Helix optional; YouTube/Kick via yt-dlp listing | YouTube Data API uploads playlist, Kick official API, Twitch EventSub WebSocket. |
| Live monitoring (rolling buffer, RTMP) | None | Stage 5. |
| Content analyst / hook / audio / QC / judge | Conversation, audio, visual, selector agents; QA = campaign rule checks | Hook detector output fields, transcript confidence, render QC (black frames, clipping, safe areas), judge with spec weights 40/25/20/15. |
| Transcription | faster-whisper | Add MLX Whisper option on Apple Silicon. |
| Video editor modes | Auto/crop/face; split screen partial | Smoothed face follow, screen follow, split screen layouts with override. |
| Captions | ASS burn-in, word chunks, height per clip | Four styles, font size, highlight words, safe area. |
| Social intelligence | Trend words list + Google Trends titles | Trend records with source/expiry/evidence; humour categories; performance DB; learned ranker after 30 outcomes; score versions. |
| Campaigns | Rules, hashtags, dates, length, checks | Payout fields, brief analysis, match score, submissions, 30-minute timer, earnings. |
| Publishing | YouTube + TikTok OAuth, by-hand posting | Publishing jobs with retry and duplicate prevention, Instagram, three publishing modes (auto off by default). |
| Local AI settings | Ollama model name field | Detect Ollama, list models, test, recommended models, resource info. |
| Scripts / docs | start.command, install.sh, README | `.env.example`, stop script, troubleshooting, feature-status table. |
| Tests | devtools rig scripts (e2e, failures, source) | `tests/` pytest suite with mocked platforms (started in Stage 1). |
