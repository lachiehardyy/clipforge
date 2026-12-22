# ClipForge feature status

Checked against the master spec on 2026-12-14. **Working** means built, wired into the dashboard and covered by
tests or a real run on the local test rig. **Partial** says what is missing. **Not built** is honest about gaps.
Nothing listed as working depends on an API that ClipForge doesn't really call.

| Area | Status | Notes |
|---|---|---|
| Local web app (FastAPI + SQLite), runs on the Mac | Working | Numbered database migrations (`schema.py`), local-only by default. |
| Dark dashboard, 12 pages, live updates | Working | React + TypeScript + Tailwind, built files committed so updates need no Node. WebSocket with polling fallback. |
| Footage permission records + expiry alerts | Working | Enforced on processing, link import, auto-scan and publishing. |
| Encrypted secrets and sign-ins | Working | Fernet key in `data/secret.key`; tokens never sent to the browser. |
| Link import (yt-dlp, stream-first) | Working, opt-in | Off by default; per creator, with a permission in force (direct or campaign). |
| Scout: monitoring via official APIs | Working, needs your keys | YouTube Data API (connected account or API key), Twitch Helix, Kick public API for live status. Kick has no API for past broadcasts, so Kick replays still come from the channel page (yt-dlp, opt-in). Falls back to yt-dlp listing without keys. Twitch EventSub not used: the daily scan plus live checks cover it. |
| Live clipping from a rolling buffer | Working | OBS → ClipForge (RTMP), a recording file OBS is writing, or a stream address you control. 30 s pieces, last 10 min kept, clip = 20 s before to 15 s after the peak, buffer deleted on stop. Tested with a file feed (`devtools/test_live.py`); not yet tried with a real OBS. |
| Watching creators live (Kick, Twitch, YouTube) | Built, untested on real platforms | livewatch.py + chat.py. Live feed found with yt-dlp (same as replays), copied into a rolling buffer (default 4 min) without re-encoding, reopened when the address expires. Chat read anonymously (Kick: Pusher chatroom, Twitch: IRC). Flagged moments are cut (~90 s) and go through the normal stream-first pipeline (judge 72+, max 3 per stream). Replay skipped when ≥80% was watched, otherwise it only fills in. Tested on the fake-stream rig with a pretend chat (`devtools/test_livewatch.py`); Kick can't be reached from the test sandbox.
| Transcription | Working | MLX Whisper on Apple Silicon Macs once you press Install MLX Whisper in Settings → Local AI (about 1 GB, it needs PyTorch; first use downloads the model), faster-whisper everywhere else and as the backup. MLX path not yet run on a real Mac. |
| Content analyst, audio, visual agents | Working | Stream-first stage 2 agents. |
| Hook detector | Working | Strongest line, time, why, payoff, delivers. |
| Viral Judge (40/25/20/15) with full verdict | Working | Plus Publish / Review / Reject; worded as an estimate. |
| Clip profiles (13, all run on every clip; pick per creator / campaign / video) | Working | Every moment is scored under every profile (rules); the pick, else the best fit, counts. `clip_profiles.py`: each profile adds its own signals, finder and judge weights, best length, caption style and local-AI prompt. Viral Moments is the original behaviour, unchanged. Your own instructions/avoid/priorities per profile (`clip_profile_notes`, migration 8) are added to that profile's brief only; old instruction profiles can be moved into a clip profile (Campaign Manager > Clip Profiles). Content Rewards Optimiser blends in a rule-based campaign fit (40%); Trend-Aware weights Social Intelligence trends. Rule-based without AI; tested with typed transcripts (`tests/test_clip_profiles.py`), not yet tuned on real footage per genre. |
| QC agent after render | Working | ffmpeg measurements; one automatic re-render for technical faults. |
| Video layouts: face / screen / split | Working | Auto, follow face, blur fill (screen), split screen. Smoothed face tracking is basic. |
| Caption styles (4) and size | Working | Bold, Gaming, Minimal, Word pop. |
| Dead air / jump cuts | Separate PR | On branch `claude/project-thread-rxalpj`; the dashboard shows its controls once merged. |
| Trends with source, evidence, expiry | Working | Google Trends daily searches (2 days) and your own. |
| Gen Z humour categories | Working | 10 categories from the words, with your keep rate. |
| Performance records | Working | Entered by you per clip; no platform analytics API is called. |
| Learned ranker after N outcomes, scoring versions | Working | Logistic fit on your decisions; only used when it beats the standard weights on held-out decisions. |
| Campaign brief analysis, match score | Working | Rule-based reading of pasted text, with the source line for each field. |
| Submissions, 30-minute timer, reminders, earnings | Working | Recorded by you; estimates labelled. Never joins or submits for you. |
| Publishing: YouTube, TikTok | Working | YouTube: your own developer keys. TikTok: a free Buffer key (built from Buffer's documentation, not yet tried with a real account), or your own TikTok app. |
| Publishing: Instagram | Not available | Official API needs a Business account, a Meta app and a public video URL. Post by hand and log it. |
| Publishing jobs, retries, duplicate guard | Working | Retries only before any bytes are uploaded. |
| Publishing modes (manual review / campaign automation / full manual) | Working | Automation off by default and gated on 30+ learned decisions, joined campaign, permission, QC, verdict. |
| Built-in AI (Settings → Local AI → Download AI model) | Built, not yet run on a real Mac | MLX in its own helper (data/ai): Llama 3.2 3B 4-bit for text, Qwen2-VL 2B 4-bit for vision. Apple Silicon + macOS 14+. Plumbing tested on Linux with tiny stand-in models; real models not tested (no Mac in CI). |
| Ollama (fallback) | Working | Used only when the built-in AI isn't downloaded or is turned off. Never assumes a model is installed. |
| Start / stop without Terminal | Working | Spotlight app to open; Settings → Quit to stop. First install still uses the installer. |
| Tests | Working | `python -m pytest tests` (52 tests, platforms mocked) and `devtools/test_e2e.py` on the local rig (20 checks). |
