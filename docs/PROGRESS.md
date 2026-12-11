# Progress log

## 2026-12-11 — session 1
### Done
- Reviewed `plan.txt`/`SKILL.md`; audited env (Python 3.13.3, no CUDA/NVENC, ffmpeg missing).
- Verified Riot end-to-end (SG2, personal key ok); confirmed timeline kill events + `gameStartTimestamp`.
- Validated anchor math against Day 3 VOD (page `startTimestamp` + 4 Swiftplay matches).
- M0: scaffolded project on D:, venv, portable FFmpeg (BtbN gpl, libass), deps, config/.env/.gitignore, scripts.
- Fixed: Account-V1 routing `asia` vs Match-V5 `sea`; `match_ids` queue fan-out; `ffmpeg/ffprobe` helper name collision.
- M2: `align_vod.py` verified (full 1080p = 4/4 inside; trimmed 720p flagged `needs_review`).
- M3 render: `render_short.py` + `make_short.py` produced verified 45s 1080x1920 Short (kill-cluster pick, hook banner).
- M3 captions: installed faster-whisper (D: cache); `caption_engine.py` works (PyAV mismatch fixed via soundfile numpy decode). Captioned probe rendered; fight-window had no speech -> graceful skip.
- Docs/skill: README + `.opencode/skills/lol-editor/SKILL.md`. Created `docs/` tracking set.

### Verified outputs
- `E:\LoL-Shorts\SG2_189087967_Xerath_45s.mp4` (45s, 1080x1920, h264, audio, hook).
- `E:\LoL-Shorts\captioned\caption_probe.mp4` (40s, 1080x1920, burned-in ASS captions).

### Next
- M4 curator scoring, then M5 tracking, then M6 CLI/GUI.
- Keep docs updated after each major change.

## 2026-12-11 — session 1 (cont.)
### Done
- Created `docs/` tracking (`PLAN/PROGRESS/IMPLEMENTATION/TESTS`) and project `AGENTS.md`.
- Caption polish: `make_captions()` returns `None` when no speech; retries with `vad_filter=False`; clamps word times; `make_short.py` logs a clean skip instead of WARN.

### Verified
- `make_captions(...)` on known no-speech window (6193s, 45s) -> `None` (no crash).

### Next
- M5: dynamic tracking (smoothed crop), static fallback.
- M6: CLI + Gradio GUI.

## 2026-12-11 — session 1 (cont. 2)
### Done
- M4 baseline curator: `core/curate.py` + `scripts/curate_vod.py` score highlights (kill density + streamer kills + multikill + audio peak) and write ranked JSON.

### Verified
- `scripts/curate_vod.py ... --window 45` ranked 4 games; top = SG2_189087967 Xerath (score 21.621, 9 kills, my=3, multi). Output `temp/ranked_clips.json`.

### Next
- M5 dynamic tracking; M6 CLI/GUI. Optional: model-based scoring layer over M4 baseline.

## 2026-12-11 — session 2 (M5)
### Done
- Implemented M5 dynamic tracking: `core/track.py` (one-euro filter, motion-centroid from ffmpeg rawvideo frame diffs at 1fps, smoothed clip-relative keyframes, FFmpeg piecewise-linear crop `x(t)`/`y(t)` expression builder).
- `core/render.py`: `render_short(...)` accepts optional `track_keyframes` and uses time-varying crop when tracking enabled; static centered crop preserved as fallback.
- `scripts/make_short.py`: added `--tracking` / `--no-tracking` flags; computes motion-centroid keyframes (clip-relative, since ffmpeg filter `t` starts at 0 after `-ss` seek) and passes to renderer.

### Notes / gotchas
- FFmpeg crop expression `if()` uses commas (`if(cond,then,else)`), not colons.
- Keyframe times must be clip-relative (0..dur), not absolute VOD seconds.
- Riot timeline positions are map coords (not screen coords) so they are not used for screen panning; motion centroid is the screen signal. Motion was mostly horizontal in the verified clip.

### Verified
- Tracked render: `E:\LoL-Shorts\SG2_189087967_Xerath_45s.mp4` (45s, 1080x1920, h264, audio) with 91 keyframes / 45 motion samples; x range ~780-1076px (dynamic). Frame extracted at 5s (`temp/track_frame_5s.jpg`).
- Static fallback: `temp\SG2_189087967_Xerath_10s.mp4` (10s, 1080x1920, h264, audio) via `--no-tracking`.

### Next
- M6: harden CLI + add Gradio review/render UI (temp on D:).

## 2026-12-11 — session 2 (M6)
### Done
- Added unified CLI `scripts/cli.py` (`align|curate|render` subcommands, `--top/--all/--tracking/--no-tracking/--no-captions/--out-dir`).
- Added Gradio GUI `scripts/gui.py` (Align & Rank table + Render top N). Uses `load_config()/apply_env()` so temp/cache stays on D:.
- Installed `gradio` into venv (D: pip cache).

### Verified
- CLI: `.venv\Scripts\python.exe scripts\cli.py --help` and `render --help` show expected commands/flags (PASS).
- GUI import/build: `import scripts.gui; build_ui()` returns `gradio.blocks.Blocks` (PASS).
- GUI smoke (agent-browser): launched on `127.0.0.1:7860`, snapshot showed expected controls (VOD path prefilled, YouTube input, window/top sliders, tracking radios, no-captions checkbox, Align & Rank/Render, status/table/log). Screenshot: `temp/gui_smoke.png`.

### Next
- Optional polish: batch/multi-VOD, model-based scoring layer, facecam calibration, AMF encoder test, end-to-end captioned speech-window render.

## 2026-12-11 — session 2 (polish verification)
### Done
- Verified end-to-end captioned speech-window render (gap from TESTS): transcribed 400s+20s speechy window -> `temp/cap_e2e.ass` (7 dialogue lines), rendered `E:\LoL-Shorts\captioned\speech_e2e_20s.mp4` (1080x1920, 20s, h264, audio) with burned-in captions + hook.
- Verified GUI end-to-end render-click via agent-browser: set YouTube/window/no-captions and clicked Render; GUI produced `E:\LoL-Shorts\SG2_189087967_Xerath_20s.mp4` (1080x1920, 20s, h264, audio, 41 keyframes/20 samples). Screenshot `temp/gui_render_smoke.png`.

### Verified
- `scripts/inspect_vod.py` on both outputs: 1080x1920, 20.0s, 30fps, h264, has_audio=True.
- Frames extracted: `temp/speech_e2e_frame.jpg`, GUI smoke screenshot `temp/gui_render_smoke.png`.

### Next
- Remaining optional polish: batch/multi-VOD, model-based scoring layer, facecam calibration, AMF encoder test.

## 2026-12-11 — session 2 (remaining polish)
### Done
- AMF encoder: confirmed `h264_amf` available and working (direct ffmpeg smoke + pipeline `render_short` 5s). Added `--encoder` to CLI.
- Batch/multi-VOD: added `scripts/cli.py batch <folder>`; infers YouTube ID from `[id]` in filename; per-VOD error isolation + summary.
- Model-based scoring: optional `--ai-score` in curate (local Ollama `/api/generate`); blends model score when available, otherwise logs `model=unavailable` and keeps deterministic baseline.
- Facecam calibration tooling: `scripts/calibrate.py` extracts reference frame; `--facecam x,y,w,h` supported in CLI render/batch.

### Verified
- AMF: `temp/amf_test.mp4` (1080x1920,2s,h264) and `temp/amf_pipeline_5s.mp4` (1080x1920,5s,h264,audio) PASS.
- Batch: `batch E:\LoL-VODs --window 10 --top 1 --no-captions --tracking --out-dir temp\batchtest` -> `BATCH DONE (1/1 ok)`, output inspected 1080x1920/10s/audio PASS.
- AI score fallback: `curate --ai-score` returned deterministic scores with `model=unavailable` (no crash).
- Calibrate frame extracted: `temp/calibrate_400s.jpg`.

### Next
- Set real facecam coords when known; test model scoring against a real local Ollama model; multi-VOD real batch when more VODs exist.
