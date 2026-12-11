# AGENTS.md — LoL-Editor

Project-specific instructions for agents working in this repo.

## Read first
- `docs/PLAN.md` (scope/decisions), `docs/IMPLEMENTATION.md` (how it works), `docs/PROGRESS.md` (latest state), `docs/TESTS.md` (what was verified).

## Storage / safety (non-negotiable)
- Code/cache/temp on `D:\Projects\LoL-Editor`; media on `E:\LoL-VODs` and `E:\LoL-Shorts`. **Never write caches, temp, models, or media to `C:`.**
- Call `core.config_loader.load_config()` before work so `apply_env()` redirects TMP/HF/pip/Gradio/torch/yt-dlp caches to D:.
- Secrets live in `.env` (git-ignored). **Never print, log, or commit secret values**; refer to env var names only. `keys/` is git-ignored.

## How to work
- Use the venv: `.venv\Scripts\python.exe ...` and FFmpeg in `bin/`.
- Prefer small, verifiable changes. Keep the static-render path working.
- For timing use the anchor invariant: `video_time = (gameStartTimestamp - anchor)/1000 + game_time`. Never trust MP4 `creation_time`. Never silently cut when a game is outside VOD bounds (`needs_review`).

## Verification (required)
- After rendering, verify with `scripts/inspect_vod.py` (expect 1080x1920, correct duration, audio) and extract/view a frame (`ffmpeg -ss N -i out.mp4 -frames:v 1 frame.jpg`).
- Do not claim a render/feature works without running it.

## Docs discipline (keep current)
After any major change (milestone, behavior change, bug fix, or verified render), update:
- `docs/PROGRESS.md` — append a dated entry (what changed, verification, next).
- `docs/TESTS.md` — commands run + PASS/FAIL/KNOWN + real outputs.
- `docs/PLAN.md` / `docs/IMPLEMENTATION.md` — when scope or design changes.

Record only commands/evidence you actually ran. Keep notes factual and brief.
