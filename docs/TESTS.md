# Tests / verification

Record real commands run and outcomes. Never record secret values.

## Environment / smoke
- [PASS] `.venv\Scripts\python.exe core\config_loader.py` — paths resolve to D:/E:, TEMP on D:.
- [PASS] `.venv\Scripts\python.exe scripts\check_space.py 8` (and 5) — E:/D: free.
- [PASS] `bin\ffmpeg.exe -version` / filters include `ass`/`subtitles` (libass present).

## API
- [PASS] `scripts/test_riot_key.py` — Ashborn#aajim resolved (SG2/sea, account routing asia), recent Swiftplay matches listed, timeline kill events = 69.
- [PASS] `scripts/test_youtube.py 75hI5d12g0A` — `actual_start=2026-12-10 19:05:29+00:00` (page).

## Media probe
- [PASS] `scripts/inspect_vod.py` on 1080p VOD: 1920x1080, 30fps, 7008.334s, h264, audio.

## Alignment
- [PASS] `scripts/align_vod.py "E:\LoL-VODs\League of Legends - Day 3 [75hI5d12g0A].mp4" 75hI5d12g0A` — 4/4 inside, `needs_review=False`.
- [PASS] Trimmed 720p copy (`E:\for edit\Copy of League of Legends - Day 3.mp4`) — flags `trim_end=True`, `needs_review=True` (no silent mis-cut).

## Render
- [PASS] `scripts/render_test.py ... 400 10 E:\LoL-Shorts\test_vertical_1080.mp4` — source 1920x1080 -> crop (550,0,820,1080) -> 1080x1420 -> 1080x1920; ffprobe 1080x1920/30fps/10s/h264/audio.
- [PASS] `scripts/make_short.py ... --window 45` (no-captions run produced) `E:\LoL-Shorts\SG2_189087967_Xerath_45s.mp4` — 45s, 1080x1920, h264, audio, hook "3x KILLS"; densest cluster selected (9 kills/45s).

## Captions
- [PASS] faster-whisper `tiny` CPU int8 installed (D: cache); model loads.
- [PASS] Captioned probe: `caption_probe.mp4` (40s, speechy window ~400s) + `temp\cap_probe.ass` generated; burned-in captions rendered.
- [PASS] No-speech window (6193s, 45s) -> `make_captions()` returns `None` (clean skip, no crash) after VAD-on/off retry.
- [KNOWN] A kill-cluster can be hype-heavy but contain no streamer speech; clip renders correctly without captions.

## Curation (M4 baseline)
- [PASS] `scripts/curate_vod.py "E:\LoL-VODs\League of Legends - Day 3 [75hI5d12g0A].mp4" 75hI5d12g0A --window 45` — ranked 4/4 games; top score 21.621 (SG2_189087967 Xerath, kills=9 my=3 multi). Wrote `temp/ranked_clips.json`.

## M5 dynamic tracking
- [PASS] `core.track` motion centroid on SG2_189087967 window (6193s, 10s): 10 samples, smoothed keyframes produced, x moved (960 -> ~840 range in sample). (command: `.venv\Scripts\python.exe -c ... motion_centroid_samples/smooth_motion_keyframes ...`)
- [PASS] Tracked render: `.venv\Scripts\python.exe scripts\make_short.py "E:\LoL-VODs\League of Legends - Day 3 [75hI5d12g0A].mp4" 75hI5d12g0A --window 45 --tracking --no-captions --out-dir "E:\LoL-Shorts"` -> `E:\LoL-Shorts\SG2_189087967_Xerath_45s.mp4`. ffprobe: 1080x1920, 45.0s, 30fps, h264, has_audio=True. 91 keyframes / 45 samples, x range 780-1076px.
- [PASS] Frame extracted: `bin\ffmpeg.exe -y -ss 5 -i "E:\LoL-Shorts\SG2_189087967_Xerath_45s.mp4" -frames:v 1 temp\track_frame_5s.jpg`.
- [PASS] Static fallback regression: `.venv\Scripts\python.exe scripts\make_short.py ... --window 10 --no-tracking --no-captions --out-dir temp` -> `temp\SG2_189087967_Xerath_10s.mp4`. ffprobe: 1080x1920, 10.0s, h264, has_audio=True.

## M6 CLI / GUI
- [PASS] `.venv\Scripts\python.exe scripts\cli.py --help` — shows `align|curate|render` subcommands.
- [PASS] `.venv\Scripts\python.exe scripts\cli.py render --help` — shows `--window/--all/--top/--out-dir/--no-captions/--tracking/--no-tracking`.
- [PASS] `.venv\Scripts\python.exe -c "import scripts.gui as g; demo=g.build_ui(); print(type(demo))"` -> `<class 'gradio.blocks.Blocks'>`.
- [PASS] GUI smoke (agent-browser 0.45.0): started `scripts/gui.py` on `127.0.0.1:7860`; `agent-browser --session lolgui-18daf20aebbd open http://127.0.0.1:7860` + `snapshot -i` showed expected controls (VOD path prefilled, YouTube input, window/top sliders, tracking radios, no-captions checkbox, Align & Rank/Render buttons, status/table/log). Screenshot saved to `temp/gui_smoke.png`.

## Polish verification (session 2 cont.)
- [PASS] End-to-end captioned speech-window short: `make_captions()` on 400s+20s (known speechy window) produced `temp/cap_e2e.ass` (7 dialogue lines). Rendered `E:\LoL-Shorts\captioned\speech_e2e_20s.mp4` via `render_short(...)` with `ass_path` + hook. ffprobe: 1080x1920, 20.0s, 30fps, h264, has_audio=True. Frame extracted: `temp/speech_e2e_frame.jpg`.
- [PASS] GUI end-to-end render-click smoke (agent-browser): launched GUI on 127.0.0.1:7860, set YouTube=`75hI5d12g0A`, window=20, no-captions=on, clicked Render. GUI log showed `Rendering SG2_189087967_Xerath_20s.mp4 (6214s + 20s) ... tracking: 41 keyframes (20 samples) ... wrote E:\LoL-Shorts\SG2_189087967_Xerath_20s.mp4 DONE`. ffprobe: 1080x1920, 20.0s, 30fps, h264, has_audio=True. Screenshot: `temp/gui_render_smoke.png`.

## AMF / batch / scoring / facecam tooling
- [PASS] `bin\ffmpeg.exe -hide_banner -encoders | findstr /i amf` shows `h264_amf` available.
- [PASS] Direct AMF encode smoke: 2s 1080x1920 clip encoded with `-c:v h264_amf` -> `temp/amf_test.mp4` (1080x1920, 2.0s, h264).
- [PASS] Pipeline AMF render: `render_short(...)` with `cfg.ffmpeg.encoder='h264_amf'` (5s, hook) -> `temp/amf_pipeline_5s.mp4` (1080x1920, 5.0s, h264, has_audio=True).
- [PASS] Batch CLI: `.venv\Scripts\python.exe scripts\cli.py batch "E:\LoL-VODs" --window 10 --top 1 --no-captions --tracking --out-dir "temp\batchtest"` discovered 1 VOD, inferred YouTube ID `75hI5d12g0A`, rendered `temp\batchtest\SG2_189087967_Xerath_10s.mp4` (1080x1920, 10.0s, h264, audio). Reported `BATCH DONE (1/1 ok)`.
- [PASS] Optional AI scoring fallback: `.venv\Scripts\python.exe scripts\cli.py curate ... --ai-score` completed; when local Ollama unavailable it logged `model=unavailable` and kept deterministic scores (no crash).
- [PASS] Calibration/frame tool: `scripts/calibrate.py` extracted `temp/calibrate_400s.jpg` (frame at 400s). `--facecam x,y,w,h` flag wired into CLI render/batch.

## Not yet tested
- Facecam composition with real calibrated coordinates (tooling exists; no coordinates set).
- Multi-VOD batch on >1 real VOD (logic verified on 1-VOD folder).
- Model-based scoring with an actual local Ollama model available.
- Motion tracking on non-LoL / heavily HUD-occluded scenes (tuned for subtle horizontal pan).
