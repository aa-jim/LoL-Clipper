---
name: lol-editor
description: Build, run, debug, or extend the LoL Auto-Shorts pipeline (local CPU tool that turns League of Legends stream VODs into vertical 1080x1920 YouTube Shorts). Use for anything touching VOD ingest, Riot Match-v5 alignment, champion/kill highlight selection, vertical cropping/rendering with FFmpeg, captions, or the CLI/GUI in D:\Projects\LoL-Editor.
---

# LoL Editor / Auto-Shorts

Local, CPU-only pipeline that converts 1–3h League of Legends stream VODs into
30–60s vertical **1080×1920** Shorts. Timing and clip choice are driven by Riot
Match-v5, so cuts land on real fights.

## Hard constraints

- Code, caches, temp live on **D:**; media on **E:**. Never write to **C:**.
  `core.config_loader.apply_env()` redirects TMP/TEMP/pip/HF/Gradio/torch/yt-dlp
  caches onto D: for the whole process tree — call `load_config()` first in any script.
- FFmpeg/FFprobe are portable binaries in `bin/` (needs `libx264` + `libass`).
- Secrets live in `.env` (git-ignored); never log or echo key values.

## Layout of the codebase

```
core/
  config_loader.py  load_config(), apply_env(), path resolution
  ffmpeg_utils.py   ffprobe_media, extract_audio_wav, extract_frames, cut_clip, run
  riot_client.py    RiotClient (Account-V1 + Match-V5), game_start_epoch, kill_events
  youtube_client.py get_actual_start (page / API anchor)
  align.py          align_vod() -> MatchMap (game -> VOD interval), save_match_map
  ingest.py         audio RMS peaks -> candidate windows
  highlights.py     pick_highlight() -> densest kill cluster in VOD time
  render.py         render_short() -> vertical composition + hook + optional .ass
scripts/            CLI entry points (see README.md)
config.yaml         tunables;  .env  secrets
```

## Core invariant: timing

`video_time = (gameStartTimestamp - streamAnchor)/1000 + game_time`

- Anchor priority: YouTube API `actualStartTime` → watch-page `startTimestamp` →
  yt-dlp `release_timestamp` (fallback). Never trust MP4 `creation_time`.
- If a game falls outside `[0, vod_duration]`, set `needs_review=True` and report —
  do **not** emit a silently wrong cut (trimmed VODs are common).

## Routing quirks (already handled — don't reintroduce)

- Account-V1 may resolve on a different routing than Match-V5 (e.g. SG2 account on
  `asia`, matches on `sea`). `RiotClient(account_routing=...)` handles the split and
  falls back across routings.
- Match-V5 `queue` accepts a single int only; `match_ids()` fans out per queue and
  dedupes.

## Recommended workflow for a new VOD

1. `scripts/check_space.py 8` — confirm free space.
2. Download at up to 1080p with yt-dlp writing `--write-info-json`:
   `yt-dlp -f "bv*[height<=1080]+ba/b[height<=1080]" --merge-output-format mp4 --write-info-json --cache-dir .cache\ytdlp -o "E:\LoL-VODs\%(title)s [%(id)s].%(ext)s" <url>`
3. `scripts/align_vod.py "<vod>" <youtube_id>` — verify `needs_review=False` and the
   printed intervals look sane before rendering anything.
4. `scripts/make_short.py "<vod>" <youtube_id>` — aligns, picks the densest kill
   cluster per game, renders one Short (`--all`, `--window N`).
5. Inspect a frame: `ffmpeg -ss 1 -i out.mp4 -frames:v 1 f.jpg` and view it.

## Rendering notes

- Static crop is `compute_game_crop(...)`: panel-aspect crop at native source height,
  then upscale to the panel. Full-height portrait crops necessarily upscale a 1080p
  source ~1.3x — acceptable and gives a desirable zoom. Prioritize clarity: keep the
  crop centered unless dynamic tracking (M5) is active.
- `render_short()` builds: cropped gameplay panel → blurred full-frame background →
  optional facecam → optional `.ass` → optional hook banner. Uses `libx264` (no NVENC
  on this machine; `h264_amf` untested).

## Verification rules (do not skip)

- Probe every rendered file with `scripts/inspect_vod.py` (expect 1080×1920, audio,
  correct duration) and view at least one extracted frame.
- Never claim a render/short "works" without checking dimensions, duration, audio,
  and a frame.
- When adding vision/ASR (torch, ultralytics, easyocr, faster-whisper), install torch
  CPU first and keep all model caches on D: via `apply_env()`.

## Extension points

- **Captions (M3):** Faster-Whisper `tiny`/`base`, CPU int8, emit `.ass` with active-word
  highlight; feed path to `render_short(ass_path=...)`.
- **AI curation (M4):** `core/highlights.py` is the deterministic seed; layer a model
  score over candidate windows via `config.ai.model` / fallbacks.
- **Dynamic tracking (M5):** champion HP-bar / long-range camera ROI → per-frame crop
  offset with one-euro smoothing; keep the static path as the fallback.
- **GUI (M6):** Gradio in `requirements-gui.txt`; keep uploads under `GRADIO_TEMP_DIR` (D:).
