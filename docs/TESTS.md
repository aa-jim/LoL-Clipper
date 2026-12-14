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

## Archive / timing / classifier (2026-12-12)
- [PASS] `python -m py_compile core\riot_archive.py core\lcu.py core\riot_client.py core\align.py scripts\archive_matches.py scripts\cli.py scripts\gui.py` -> COMPILE OK.
- [PASS] `python scripts\archive_matches.py --list` -> `archive: D:\Projects\LoL-Editor\.cache\riot\archive` / `0 game(s)`.
- [PASS] `python scripts\archive_matches.py --no-lcu --days 30` -> `migrated .cache/riot -> archive: 6 match(es), 6 timeline(s)`; `riot history: 15 match(es)`; `ARCHIVE DONE: captured=9 skipped=6 failed=0`; archive now 15 games with timelines.
- [PASS] `python scripts\cli.py align "E:\LoL-VODs\League of Legends - Day 2 [bPH7VatSZtw].mp4" bPH7VatSZtw --match-id SG2_188469632` -> `WARN skipping SG2_188469632: HTTP 404`; `WARNING: no Riot match covers VOD 1525-3742s (2217s gap)`; games `SG2_188467536 434.8-1524.8s`, `SG2_188471128 3741.9-5497.9s`; `clock_offset=+11.0s`.
- [PASS] Classifier dump (inline script): game 1 `1063.2 Shutdown`, `1066.6 Double Kill` (multi=2, streak=2); game 3 `736.6/1051.9/1488.3 Double Kill`, `1613.1 Killing Spree + Shutdown`.
- [PASS] `python scripts\cli.py curate ... day2 ... --top 12` -> 6 ranked candidates; top `[Double Kill] SG2_188467536 Caitlyn vod=1477-1522s value=4.8`, then 3 Master Yi doubles (4455/4769/5205s).
- [PASS] `python scripts\cli.py render ... day2 --top 1 --window 45 --no-captions --no-tracking --crop-mode wide --out-dir temp\verify_timing` -> `temp\verify_timing\SG2_188467536_Caitlyn_DoubleKill_45s.mp4`.
- [PASS] `python scripts\inspect_vod.py temp\verify_timing\SG2_188467536_Caitlyn_DoubleKill_45s.mp4` -> 1080x1920, 30fps, 45.0s, h264, has_audio=True.
- [PASS] Frame at local 24s (`temp\verify_timing\frame_24.jpg`) shows the in-game `DOUBLE KILL!` banner, confirming the +11s offset puts the payoff inside the clip.
- [PASS] GUI analyze path (no server): `from scripts.gui import analyze` on Day 2 -> 6 rows; status includes `offset=+11.0s` and the 1525–3742s coverage warning.

### KNOWN
- `SG2_188469632` (Day 2 19/3/2 Caitlyn) is absent from Match-V5 (HTTP 404 on sea/asia/americas/europe) and from the archive. Client was closed during this session, so LCU capture has not been exercised yet.
- `wide` crop mode is a 1080x1080 square crop, not full source width (see note above).

## Recovered game + always-on archiver (2026-12-12, session 5)
- [PASS] `python -m py_compile core\champions.py core\lcu.py core\riot_archive.py core\riot_client.py core\align.py core\config_loader.py scripts\archive_matches.py scripts\cli.py scripts\gui.py` -> COMPILE OK.
- [PASS] LCU capture (client open): `python scripts\archive_matches.py --match-id 188469632 --force` -> `client: https://127.0.0.1:50607`, `riot: HTTP 404`, `captured via lcu`; archive then had `SG2_188469632` with `timeline=True` (70 CHAMPION_KILL events, participantId 5 = `Ashborn#aajim`, 19/3/2, win, 1668s).
- [PASS] HUD clock probe: `python scripts\probe_game_start.py --vod "...Day 2.mp4" --youtube bPH7VatSZtw --match-id SG2_188469632 --at 1900 --clock 2:35` -> `clock 2:35 = 155s at VOD 1900.0s`, `in-game 0:00 -> VOD 1745.0s`, `in-game 0:00 UTC = 2026-12-07T22:10:12+00:00`. Cross-check at VOD 2500 with `12:35` gives the same 1745.0s.
- [PASS] `python scripts\archive_matches.py --apply-overrides` -> `SG2_188469632: start set from override`; `--reindex` -> `reindexed 26 match(es)`; `--list` -> `SG2_188469632 Caitlyn 19/3/2 start=2026-12-07T22:10:12+00:00 dur=1668 src=lcu timeline=True`.
- [PASS] `python scripts\cli.py align "...Day 2..." bPH7VatSZtw` -> 3 games, no coverage warning: `434.8-1524.8s`, `1745.0-3413.0s` (conf 0.6, archived/override), `3741.9-5497.9s`; `clock_offset=+11.0s needs_review=False`.
- [PASS] Override precedence via CLI: `... align "...Day 2..." bPH7VatSZtw --game-start SG2_188471128=3740` -> third game becomes `3740.0-5496.0s` (conf 0.6), i.e. `--game-start` beats Riot's value.
- [PASS] Classifier on the recovered timeline (VOD s): First Blood 1847, Double 1850, Spree 1939, Rampage 2072, Unstoppable 2345, Dominating 2463, Double+Godlike 2473, Shutdown 2673, Double+Spree 2723, Unstoppable 2905, Dominating 2944, Double 3087, Triple 3095, Rampage 3201, Unstoppable+Shutdown 3229, Dominating 3304.
- [PASS] `python scripts\cli.py curate "...Day 2..." bPH7VatSZtw --top 20` -> 13 candidates; top 3 all from the recovered game: `[Godlike]` 2446-2491s score 28.25, `[Triple Kill]` 3065-3110s 27.10, `[Double Kill]` 2697-2742s 23.64.
- [PASS] `python scripts\cli.py render "...Day 2..." bPH7VatSZtw --top 2 --window 45 --no-captions --no-tracking --crop-mode wide --out-dir temp\verify_g2` -> `SG2_188469632_Caitlyn_Godlike_45s.mp4`, `SG2_188469632_Caitlyn_TripleKill_45s.mp4`.
- [PASS] `python scripts\inspect_vod.py` on both -> 1080x1920, 30fps, 45.0s, h264, has_audio=True.
- [PASS] Frames: `triple_30.jpg` (local 30s) shows `TRIPLE KILL!`; `godlike_27.jpg` (local 27s) shows `SHUT DOWN!` — both banners are inside the clip.
- [PASS] Idempotent sweep with the client closed: `python scripts\archive_matches.py --days 30` -> `ARCHIVE DONE: captured=0 upgraded=0 skipped=15 failed=0`; archive = 26 matches, 26 with timelines.
- [PASS] GUI analyze path (no server) resolves the same 3 games from `config.yaml` alone (no CLI overrides): 9 rows, `anchor=2026-12-07T21:41:18+00:00 (youtube) | offset=+11.0s | games=3 | ranked=9 | needs_review=False`, top 3 all `SG2_188469632`.
- [PASS] Live-start capture unit check (mocked LiveClient `gameTime=420`): `capture_live_start` returned the game id and stored `now - 420`, i.e. implied game time 420s on read-back; test key removed afterwards.
- [PASS] Autostart: `cmd /c scripts\install_archive_autostart.cmd` -> shortcut in `%APPDATA%\...\Startup`, watcher started; `.cache\logs\archive_watch.pid` holds the live PID and `.cache\logs\archive.log` shows `watching every 120s` + `riot history: 15 match(es)`.

### KNOWN
- `schtasks /Create /SC ONLOGON` is denied on this machine ("Access is denied"), so autostart uses a Startup-folder shortcut instead of a Scheduled Task. It still runs at logon, but only after the desktop appears.
- Two `pythonw.exe` processes appear per watcher: the venv launcher shim plus the real interpreter. The single-instance lock is held by the real one, so a second launch exits cleanly.
- `wide` mode leaves ~840px (44%) of blurred filler at the bottom when facecam and captions are both off — tracked as problem #8.


## Output layout B + GUI help (2026-12-12)
- [PASS] `.venv\Scripts\python.exe -m py_compile core\render.py scripts\cli.py scripts\gui.py` -> COMPILE OK.
- [PASS] Path-layout smoke (no render): `clip_output_path('E:/LoL-Shorts','E:/LoL-VODs/League of Legends - Day 2 [bPH7VatSZtw].mp4',2,'SG2_188469632','Caitlyn','Triple Kill',45)` -> `E:\LoL-Shorts\League of Legends - Day 2 [bPH7VatSZtw]\02_SG2_188469632_Caitlyn\SG2_188469632_Caitlyn_TripleKill_45s.mp4`; no-label case -> `...\01_SG2_188467536_Caitlyn\SG2_188467536_Caitlyn_45s.mp4`; `vod_output_dir` -> `E:\LoL-Shorts\League of Legends - Day 2 [bPH7VatSZtw]`. Empty test folders removed after check.
- [PASS] GUI build smoke: `from scripts.gui import build_ui; build_ui()` -> `UI BUILD OK` (Gradio accepted `info=` on inputs).
- [NOT RUN] Full render into the new folder layout (path logic verified; next real render will confirm end-to-end).

## Day 6 recovery + live-start fix (2026-12-14)
- [PASS] Riot re-check (raw GET): `SG2_189692004` HTTP 404, `SG2_189694157` HTTP 404.
- [PASS] VOD probe (YouTube `F06HQ5H1edE`, anchor `2026-12-13T20:43:01Z`, duration 6592.8s): clock crops at VOD 585=02:00, 885=07:00 -> 0:00 ~464.5s; 2112=01:59, 2412=06:59 -> 1992.5s; 3927=01:59, 4227=06:59 -> 3807.5s; 5254=01:59, 5554=06:59 -> 5134.5s. Images `temp/probe_g{1..4}_*.png`.
- [PASS] Measured Day 6 clock offset vs Riot starts: 6.09s (`SG2_189689294`) and 6.57s (`SG2_189691860`) -> `clock_offset_by_stream.F06HQ5H1edE = 6.3`.
- [PASS] `python -m py_compile core\align.py core\lcu.py core\riot_archive.py scripts\archive_matches.py scripts\probe_game_start.py` -> COMPILE OK.
- [PASS] Inline unit checks: `_stream_clock_offset` -> 6.3 for id and URL, None for unknown; `append_live_sample` dedupes (1000.2, new) then (1000.2, dup); `find_live_start` by id / creation window / miss; `save_match` gives `riot` without sample, `live` with sample, keeps `override`; LCU stub: `/lol-gameflow/v1/session` -> id 189999, fallback old path -> 42, both missing -> `LCU 404`/`gameflow session not found`.
- [PASS] Mocked `capture_live_start` (fake `LiveClient.gameTime()=42`, patched archive writers): with a game id -> `append(..., id=123, game_time=42)` + `set_live_start(123)`; with the session 404ing -> still `append(..., id=None)` and returns the 0:00 epoch. Start matched `now-42` within 0.1s.
- [PASS] `python scripts\archive_matches.py --apply-overrides` -> `SG2_189692004` and `SG2_189694157` start set from override (2 applied, 0 missing).
- [PASS] `python scripts\cli.py align "E:\LoL-VODs\League of Legends - Day 6 [F06HQ5H1edE].mp4" F06HQ5H1edE` -> 4 games: 464.7-1894.7, 1992.3-3382.3, 3807.2-5068.2, 5134.3-6543.3; `clock_offset=+6.3s needs_review=False`.
- [PASS] `python scripts\cli.py curate ... F06HQ5H1edE --max-per-game 3 --top 12` -> top `[Legendary] SG2_189694157 6276-6321s 67.18`, `[Legendary] SG2_189692004 3139-3184s 52.31`.
- [PASS] `python scripts\cli.py render ... F06HQ5H1edE --top 3 --max-per-game 3 --crop-mode wide --no-tracking --no-captions` -> `E:\LoL-Shorts\League of Legends - Day 6 [F06HQ5H1edE]\04_SG2_189694157_Aatrox\...@6275s.mp4`, `...@6374s.mp4`, `\02_SG2_189692004_Aatrox\...@3139s.mp4`.
- [PASS] `python scripts\inspect_vod.py` on all 3 -> 1080x1920, 30fps, 45.0s, h264, has_audio=True.
- [PASS] Frames `temp\day6_g2_payoff.jpg` (local 23s: `Ashborn is godlike!`), `temp\day6_g4_payoff.jpg` (local 22s: `Ashborn is legendary!`), `temp\day6_g4b_payoff.jpg` (triple-kill feed) confirm payoffs inside clips.
- [PASS] Watcher restarted (killed old pythonw pair, launched `scripts\archive_watch.cmd`): log shows `watching every 120s`.

### KNOWN
- Live-start capture has not yet been observed in a real game after the endpoint fix (League client was closed); needs one live game to confirm the log line and `live_samples.json` entry.
