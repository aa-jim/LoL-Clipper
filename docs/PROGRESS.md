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

## 2026-12-12 — session 3 (quality fixes #1-#4)
### Done
- #1 Framing: added crop modes `center|medium|wide` (wide shows full 1920 source width) in config/CLI/GUI; `--crop-mode`.
- #2 Timing: event-aware highlight window anchors to last cluster/my-kill + 7s post-roll (includes payoff/callout).
- #3 More highlights: `pick_highlights()` multi-candidate per game (clusters + my multikills/sprees), deduped; CLI `--per-game` (curate default 3).
- #4 Compilation: `core/compile.py` concat + CLI `--compilation`/`--compilation-name`.

### Verified
- #1 `cli.py render ... --crop-mode wide --no-tracking --window 10` -> `temp/widetest/SG2_189087967_Xerath_10s.mp4` (1080x1920,10s,h264,audio) + frame extracted.
- #2 highlights compile; Day 3 windows recomputed with post-roll.
- #3 `cli.py curate ... --per-game 2 --top 10` on Day 3 -> 8 distinct candidates (2 per game).
- #4 concat of 2 clips -> `temp/comp_test.mp4` (1080x1920,20.03s,h264,audio).

### Next
- User visual confirmation on Day 2/Day 3 rerenders (wide/static), tune crop per champ, and diagnose missing Day 2 19/3/2 Caitlyn match via align output.


## 2026-12-12 — session 4 (permanent archive, timing offset, raw-timestamp classifier)
### Done
- Added permanent match archive `core/riot_archive.py` (`<cache_dir>/riot/archive/{index.json,matches,timelines}`); `RiotClient` now reads the archive before the network and writes through on every successful fetch, so a match that later vanishes from Match-V5 still clips.
- Added `core/lcu.py` (lockfile discovery + client API + Match-V5 normalisation) and `scripts/archive_matches.py` (`--days`, `--match-id`, `--no-lcu`, `--watch`, `--list`, cache migration). Client-only games can be snapshotted while the client is open.
- Wired `riot.clock_offset_s` (11.0) into `core/align.py` and `--clock-offset` into the CLI. The measured gap is real: in-game 0:00 is ~11s after Riot's `gameStartTimestamp`.
- Merged `--match-id` / `riot.extra_match_ids` into alignment so archived or hand-supplied ids are clipped even when `by-puuid` omits them; per-match Riot errors no longer abort the whole VOD.
- Added coverage reporting: gaps > 8 min print `WARNING: no Riot match covers VOD x-y` and set `needs_review`.
- Rewrote `core/highlights.py` classification from raw `timestamp`/`killerId`/`victimId` (multikills within 10s, real spree tiers 3/4/5/6/7/8+, shutdowns, first blood). Riot's own `killType`/`multiKillLength`/`killStreakLength` are no longer used (they are empty/broken on this account).
- Exposed crop mode in CLI/GUI, per-game 1–5 (default 3), compilation checkbox + name, tracking default off (static crop).
- **Correction to the previous entry:** `wide` is a 1080x1080 square gameplay panel (crops 1080px of the 1920 source), not “full 1920 width”. `center` = 821px, `medium` = 960px of source width.

### Verified
- Archive: `archive_matches.py --list` -> 0; `--no-lcu --days 30` migrated 6 cached matches, captured 9 more (`captured=9 skipped=6 failed=0`), 15 matches total.
- Day 2 align: `SG2_188467536` 434.8–1524.8s, `SG2_188471128` 3741.9–5497.9s at `clock_offset=+11.0` (matches the observed 00:00 clock at ~435s / ~3742s).
- `SG2_188469632` (the 19/3/2 Caitlyn game) still returns HTTP 404 from Match-V5 and is not in the archive yet; the gap warning fires for VOD 1525–3742s.
- Classifier on archived games: game 1 double kill at 1066.6s; game 3 doubles at 736.6 / 1051.9 / 1488.3s and Killing Spree at 1613.1s.
- Curate: 6 labeled candidates (top: Caitlyn Double Kill 1477–1522s, score 21.72).
- Render: `temp/verify_timing/SG2_188467536_Caitlyn_DoubleKill_45s.mp4` (wide, static, no captions) — `DOUBLE KILL!` banner visible in `frame_24.jpg` at local 24s, i.e. the payoff is inside the clip.

### Next
- Capture `SG2_188469632` via the League client (`archive_matches.py --match-id 188469632`) and verify its timeline; if the client also lacks it, add a banner/callout video fallback for that game.


## 2026-12-12 — session 5 (recovered the missing game, always-on archiver)
### Done
- **Recovered `SG2_188469632`** (Day 2 19/3/2 Caitlyn, the match Match-V5 404s): captured match + 70-event timeline from the open client, stamped our canonical puuid by riot-id, champion name resolved to `Caitlyn`.
- Exact in-game start read off the VOD HUD clock: `02:35` at VOD 1900s and `12:35` at VOD 2500s both give **0:00 = VOD 1745.0s** => `gameStartTimestamp = 2026-12-07T22:10:12Z` (anchor `21:41:18`).
- Start-resolution chain in `core/align.py`: `riot.match_start_overrides` / `--game-start MATCH_ID=VOD_SECONDS` -> archived live sample -> Riot -> `gameCreation + loading_offset_s` (estimate, `needs_review` + note). Overrides also *discover* matches Riot's index omits when their start lands inside the VOD. Archived matches inside the VOD window are aligned automatically.
- `scripts/probe_game_start.py`: extract the HUD clock crop, `--clock M:SS`, prints the VOD 0:00 time, the ready `--game-start` argument and the ISO config override.
- Always-on archiver hardened: logon startup (`scripts/archive_watch.cmd` + `install_archive_autostart.cmd`, Startup-folder shortcut because `schtasks /SC ONLOGON` returns "Access is denied" here), single-instance lock, `--quiet` + `.cache/logs/archive.log`, live 0:00 sampling while `InProgress`, Riot sweep only every ~30 min when the client is closed, `--apply-overrides`, `--reindex`.
- `core/riot_client.py`: `fetch_match()` (no archive fallback) so an upgrade attempt can distinguish "Riot finally has it" from "still 404"; archive captures now record `metadata.accountPuuid` so index champion/kills columns populate.
- `core/champions.py` (championId -> name) and `core/lcu.LiveClient` (Live Client Data API `gameTime`).
- `core/render.py`: the gameplay panel is now vertically centred when the facecam is off (it stays top-aligned only when a facecam fills the bottom slot), so the blurred filler is split evenly instead of leaving a hard edge with an empty slab below.

### Verified
- Day 2 align now returns 3/3 games, no coverage gap, `needs_review=False`: `SG2_188467536` 434.8–1524.8s, `SG2_188469632` 1745.0–3413.0s, `SG2_188471128` 3741.9–5497.9s.
- `--game-start SG2_188471128=3740` shifts that game to exactly 3740.0s — the CLI override path works and beats the Riot value.
- Classifier on the recovered timeline: First Blood 1847, Double 1850, Spree 1939, Rampage 2072, Unstoppable 2345, Dominating 2463, Double+Godlike 2473, Shutdown 2673, Double+Spree 2723, Unstoppable 2905, Dominating 2944, Double 3087, **Triple 3095**, Rampage 3201, Unstoppable+Shutdown 3229, Dominating 3304 (VOD seconds).
- Curate Day 2: 13 candidates, top 3 now all from the recovered game (`[Godlike]` 2446–2491s score 28.2, `[Triple Kill]` 3065–3110s 27.1, `[Double Kill]` 2697–2742s 23.6).
- Renders (static, `--crop-mode wide`, no captions/tracking): `temp/verify_g2/SG2_188469632_Caitlyn_Godlike_45s.mp4` and `..._TripleKill_45s.mp4` — both `inspect_vod.py` PASS (1080x1920, 30fps, 45.0s, h264, audio).
- Frames confirm the payoff is inside: `TRIPLE KILL!` at local 30s of the triple clip, `SHUT DOWN!` at local 27s of the "Godlike" clip (that window contains a streak kill *and* a shutdown; the label picks the higher-value one).
- Archive is now 26 matches, 26 with timelines; `archive_matches.py --days 30` is idempotent (`captured=0 upgraded=0 skipped=15 failed=0`) and `--list` shows real champion/kills (`SG2_188469632 Caitlyn 19/3/2 src=lcu timeline=True`).
- Watcher installed and running via the Startup shortcut (lock owner PID in `.cache/logs/archive_watch.pid`, log lines in `.cache/logs/archive.log`).
- Panel centring: `temp/verify_center/SG2_188469632_Caitlyn_Godlike_45s.mp4` (wide, static) — `inspect_vod.py` PASS and `centered_27.jpg` shows the square panel centred with even blur above/below and `SHUT DOWN!` still legible; `..._Godlike_25s.mp4` (default `center` mode) also PASS with the taller panel centred (`center_mode_12.jpg`).

### Next
- User visual check of the two Day 2 clips; decide on the `wide`-mode dead space (#8) and whether to keep the facecam slot reserved.
- When the client is open: confirm live-start sampling during a real game, and that a new game is archived within ~2 min of the scoreboard appearing.


## 2026-12-12 ? session 5 cont. (output folder layout B + GUI help)
### Done
- Output layout B for rendered clips: `<base>/<vod-stem>/<nn>_<match_id>_<champ>/<clip>.mp4` (e.g. `E:\LoL-Shorts\League of Legends - Day 2 [bPH7VatSZtw]\02_SG2_188469632_Caitlyn\SG2_188469632_Caitlyn_TripleKill_45s.mp4`). `match-no` is the game's order in the VOD (1-based). Compilation goes in the VOD folder (`<vod-stem>/<name>.mp4`).
- Implemented in `core/render.py` (`clip_output_path`, `vod_output_dir`) and wired in `scripts/cli.py` + `scripts/gui.py`.
- GUI: added `info=` help text to all inputs/fields and a tip line explaining Align & Rank vs Render + the output path.

### Verified
- `python -m py_compile core\render.py scripts\cli.py scripts\gui.py` -> COMPILE OK.
- Path helper smoke (local): produced `E:\LoL-Shorts\League of Legends - Day 2 [bPH7VatSZtw]\02_SG2_188469632_Caitlyn\SG2_188469632_Caitlyn_TripleKill_45s.mp4` and `...\01_SG2_188467536_Caitlyn\SG2_188467536_Caitlyn_45s.mp4`; `vod_output_dir` -> `E:\LoL-Shorts\League of Legends - Day 2 [bPH7VatSZtw]`. (Empty test dirs cleaned up; no render run.)
- `from scripts.gui import build_ui; build_ui()` -> `UI BUILD OK` (confirms Gradio accepts the new `info=` fields).

### Next
- User visual check of the two Day 2 clips; confirm new folder layout on the next real render.

## 2026-12-14 — Day 6 recovery + live-start root cause
### Done
- Recovered exact starts for the two Day 6 19-kill games that had no start (Match-V5 still returns HTTP 404 for `SG2_189692004` and `SG2_189694157`; LCU archive had match + timeline only). Probed the VOD HUD clock twice per game: g1 465->2:00 / 885->7:00 (0:00 ~464.5s), g2 2112->1:59 / 2412->6:59 (1992.5s), g3 3927->1:59 / 4227->6:59 (3807.5s), g4 5254->1:59 / 5554->6:59 (5134.5s).
- Added both games to `riot.match_start_overrides` in `config.yaml`; added `riot.clock_offset_by_stream` (`F06HQ5H1edE: 6.3`, measured 6.1s/6.6s from the Riot-known games vs HUD clock) and made `core/align.py` use it.
- Fixed `core/align.py` offset semantics: `live` and `estimated` starts are already true in-game 0:00 and no longer get `clock_offset_s` added; only Riot/override timestamps do. (The old fallback `gameCreation+60` was effectively +71s due to this.)
- **Live-start root cause:** `LcuClient.gameflow_session()` called `/lol-gameflow/v1/gameflow-session`, which 404s (135 watcher errors since Dec 12, `live_starts.json` was `{}` — live sampling had never succeeded; today's "correct" matches came from Riot). Fixed endpoint to `/lol-gameflow/v1/session` (old path kept as fallback); `capture_live_start()` now tolerates a missing game id and samples by wall clock into append-only `live_samples.json`, dedupes repeated samples, never throws into the watch loop, and the watch loop fast-polls (10s) until a sample lands.
- `save_match()` now prefers a live 0:00 sample (exact) over Riot's timestamp, except when a manual override exists; `find_live_start()` pairs by `gameId` then by `gameCreation` window. Restarted the running watcher so it loads the new code.

### Verified
- `archive_matches.py --apply-overrides` -> both starts set (override).
- `cli.py align "Day 6..." F06HQ5H1edE` -> 4/4 inside: 464.7-1894.7, 1992.3-3382.3, 3807.2-5068.2, 5134.3-6543.3; `clock_offset=+6.3s needs_review=False`; no coverage warnings.
- Rendered 45s wide/static/no-captions clips to `E:\LoL-Shorts\League of Legends - Day 6 [F06HQ5H1edE]\...` (both 19-kill games); `inspect_vod.py` PASS (1080x1920, 30fps, 45.0s, h264, audio); frames show `Ashborn is godlike!`, `Ashborn is legendary!`, and a triple-kill feed.
- Unit checks: stream-offset lookup, live-sample dedupe/pairing by id/creation, save_match live-vs-riot-vs-override, LCU session new endpoint + fallback + both-missing.

### Next
- Confirm live capture on the user's next game (watcher log should show `live start ... 0:00 at ...` and `live_starts.json`/`live_samples.json` get an entry).
