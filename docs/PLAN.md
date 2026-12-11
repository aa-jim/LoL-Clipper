# Plan — LoL Auto-Shorts

## Goal
Turn 1–3h LoL stream VODs into 30–60s vertical 1080x1920 YouTube Shorts (CPU-only), prioritizing real fight moments and captioned output.

## Constraints
- Storage: code/cache/temp on `D:\Projects\LoL-Editor`; media on `E:\LoL-VODs` + `E:\LoL-Shorts`; never write to `C:`.
- Secrets in `.env` (git-ignored). Never log or echo key values.
- Verify renders (ffprobe dims/duration/audio + an extracted frame) before claiming success.

## Milestones
- [x] M0 Env/scaffold: venv, portable ffmpeg (libx264+libass), config, `.env`, scripts.
- [x] M1 Ingest (audio): RMS rolling-percentile hype peaks -> candidate windows (`core/ingest.py`).
- [x] M2 Align: YouTube anchor + Riot Match-v5 `gameStartTimestamp` -> VOD intervals; flag trimmed/out-of-bounds (`core/align.py`).
- [x] M3 Render+captions: static vertical render + hook (`core/render.py`); Faster-Whisper captions (`core/caption_engine.py`, tiny/int8 CPU, numpy decode) with VAD-off fallback; no-speech windows skip captions gracefully.
- [x] M4 AI curator (baseline): deterministic score/rank (kill density + my-kills + multikill + audio peak) -> `ranked_clips.json` (`core/curate.py`). Model-score layer still optional.
- [x] M5 Dynamic tracking: per-frame crop following champion/camera (one-euro smoothing); static fallback. Implemented as motion-centroid (frame-diff) horizontal tracking with one-euro smoothing; falls back to static when no samples.
- [x] M6 CLI/GUI: one-command CLI + Gradio review/render UI (temp on D:). `scripts/cli.py` (align/curate/render) + `scripts/gui.py` (Gradio review/render).

## Key decisions
- Anchor = YouTube page `startTimestamp` / API `actualStartTime` / yt-dlp `release_timestamp`; never MP4 `creation_time`.
- Mapping: `video_time = (gameStartTimestamp - anchor)/1000 + game_time`; negative allowed; trimmed => `needs_review=True`.
- Riot: platform `sg2`, match routing `sea`, account routing `asia` (fallback across routings). Match-V5 `queue` is single-int per request (fan-out + dedupe).
- Highlight seed = densest champion-kill cluster from Match-V5 timeline (deterministic), then layer scoring.

## Open forks / polish status
- [x] Caption behavior when no speech: skip silently (and log). Verified with speech-window end-to-end render.
- [x] `h264_amf` tested on this machine: works (ffmpeg encoder present; pipeline render verified). Select via `config.ffmpeg.encoder` or `--encoder h264_amf`.
- [x] Batch/multi-VOD: `scripts/cli.py batch <folder>` (infers YouTube ID from `[id]` in filename).
- [x] Model-based scoring layer: optional `--ai-score` (local Ollama); falls back to deterministic when unavailable.
- [x] Facecam calibration tooling: `scripts/calibrate.py` extracts a frame; pass `--facecam x,y,w,h` or set `config.facecam`. (No facecam coordinates calibrated yet - requires visual pick.)
- HUD handling / crop tuning (motion-centroid is subtle horizontal only; no true champion ID tracking).
- Whether to re-download/keep 1080p VODs long-term (E: space is limited).
