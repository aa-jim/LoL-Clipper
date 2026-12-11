# Implementation

## Data flow
VOD + YouTube URL -> anchor (`core/youtube_client.py`) -> Riot matches/timelines (`core/riot_client.py`) -> align (`core/align.py`) -> highlight pick (`core/highlights.py`) / candidates (`core/ingest.py`) -> optional captions (`core/caption_engine.py`) -> optional tracking (`core/track.py`) -> render (`core/render.py`) -> `E:\LoL-Shorts`.

CLI/GUI: `scripts/cli.py` wraps align/curate/render; `scripts/gui.py` is a small Gradio Blocks UI (calls same core functions).

## Modules
- `core/config_loader.py` — loads `.env` + `config.yaml`; resolves paths; `apply_env()` redirects TMP/HF/pip/Gradio/torch/yt-dlp caches to D: (call first).
- `core/ffmpeg_utils.py` — ffprobe/ffmpeg helpers, full/segment audio extraction, frame extraction, cuts.
- `core/riot_client.py` — Riot API (account routing fallback; per-queue match_ids fan-out; disk cache under `.cache/riot`). Pure helpers: `game_start_epoch`, `participant`, `kill_events`.
- `core/youtube_client.py` — resolves stream-start anchor (API -> page scrape).
- `core/align.py` — anchor + `gameStartTimestamp` mapping; emits `MatchMap` with `needs_review`/trim flags.
- `core/ingest.py` — audio RMS peaks (numpy/soundfile) -> merged candidate windows.
- `core/highlights.py` — densest champion-kill cluster -> VOD-time window.
- `core/curate.py` — deterministic ranking over highlight windows (kill density + my-kills + multikill + audio peak) -> `ranked_clips.json`.
- `core/caption_engine.py` — Faster-Whisper word timestamps -> `.ass` (active-word highlight); decodes audio via ffmpeg+soundfile (no PyAV decode path).
- `core/track.py` — M5 dynamic tracking: motion-centroid (frame-diff, ffmpeg rawvideo pipe, 1fps samples) + one-euro smoothing -> clip-relative crop keyframes; builds FFmpeg piecewise-linear crop expressions. Static fallback when no samples / tracking disabled.
- `core/render.py` — 1080x1920 composition (center gameplay panel + blurred bg + optional facecam/`.ass`/hook). Accepts optional `track_keyframes` for time-varying crop.

## Invariants
- Never trust MP4 `creation_time`. Never silently cut when a game is outside VOD bounds (`needs_review`).
- Never write caches/temp/media to `C:`.
- Reuse cached Riot match/timeline JSON (immutable).
- Render verification = ffprobe (1080x1920, duration, audio) + extracted frame.

## Config / secrets
- `config.yaml` = tunables/paths. `.env` = secrets (`RIOT_API_KEY`, optional `YOUTUBE_API_KEY`); `.env.example` committed, `.env`/`keys/` ignored.
