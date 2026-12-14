# Implementation

## Data flow
VOD + YouTube URL -> anchor (`core/youtube_client.py`) -> permanent match archive (`core/riot_archive.py`) / Riot API (`core/riot_client.py`) / LCU capture (`core/lcu.py`) -> align (`core/align.py`, `clock_offset_s`) -> highlight pick (`core/highlights.py`, raw-timestamp classification) / candidates (`core/ingest.py`) -> optional captions (`core/caption_engine.py`) -> optional tracking (`core/track.py`) -> render (`core/render.py`) -> `E:\LoL-Shorts`.

CLI/GUI: `scripts/cli.py` wraps align/curate/render; `scripts/gui.py` is a small Gradio Blocks UI (calls same core functions). `scripts/archive_matches.py` snapshots recent matches/timelines before they roll off; `scripts/archive_watch.cmd` + `scripts/install_archive_autostart.cmd` run it at every logon. `scripts/probe_game_start.py` reads a game's exact 0:00 off the VOD HUD clock.

## Always-on match archive
Two retention rules can lose a game before its VOD exists: Match-V5 shard gaps (e.g. `SG2_188469632` 404s on every routing) and the client keeping only ~20 recent games. So a watcher runs at logon:

- `scripts/archive_matches.py --watch --interval 120 --quiet` (launched by `scripts/archive_watch.cmd`; installed as a per-user Startup shortcut because `schtasks /SC ONLOGON` is denied on this machine).
- While a game is in progress it polls the Live Client Data API and stores `time.time() - gameTime` as that game's exact in-game 0:00. Samples go to `live_starts.json` keyed by client `gameId` **and** to an append-only `live_samples.json` list, so a sample still lands when the session endpoint has no game id. On capture, `find_live_start()` pairs a game with its sample by `gameId`, or by `gameCreation` window (0:00 is always after creation and within 10 min) — a live sample beats Riot's loading-screen timestamp.
- After the game it captures match + timeline from the client, stamps our puuid by `riotIdGameName`/`riotIdTagline` (client puuids are UUIDs, Riot's are 78-char), and upgrades to Match-V5 data later if Riot's index catches up (`needs_upgrade`, retried at most every 6 h).
- `--apply-overrides` stamps `riot.match_start_overrides` into already-archived matches; `--reindex` rebuilds `index.json` from the match files (also fixes champion/kills columns).

## Modules
- `core/config_loader.py` — loads `.env` + `config.yaml`; resolves paths; `apply_env()` redirects TMP/HF/pip/Gradio/torch/yt-dlp caches to D: (call first).
- `core/ffmpeg_utils.py` — ffprobe/ffmpeg helpers, full/segment audio extraction, frame extraction, cuts.
- `core/riot_client.py` — Riot API (account routing fallback; per-queue match_ids fan-out; disk cache under `.cache/riot`; reads/writes the permanent archive first). `fetch_match()` skips the archive fallback so the archiver can tell "Riot has it" from "Riot 404s it". Pure helpers: `game_start_epoch`, `participant`, `kill_events`.
- `core/riot_archive.py` — permanent JSON archive (`<cache_dir>/riot/archive`) with an index; survives cache cleaning and Match-V5 retention gaps. Also stores live 0:00 samples: `live_starts.json` (keyed by client `gameId`) and `live_samples.json` (append-only, wall-clock keyed fallback). `find_live_start()` resolves both.
- `core/lcu.py` — League client (LCU) lockfile discovery + `/lol-match-history` reads, normalised to Match-V5 shape; `LiveClient` (port 2999) reads `gameTime` while a game runs; `gameflow_phase()`/`gameflow_session()`/`current_game_id()` drive the watcher. The session endpoint is `/lol-gameflow/v1/session` (the old `/lol-gameflow/v1/gameflow-session` 404s; it is kept only as a fallback).
- `core/champions.py` — championId -> display name (LCU `/lol-game-data/assets/v1/champion-summary.json`, Data Dragon fallback, cached in `.cache/ddragon/champions.json`); client captures have no `championName`.
- `core/youtube_client.py` — resolves stream-start anchor (API -> page scrape).
- `core/align.py` — anchor + `gameStartTimestamp` mapping with an explicit start-resolution chain: `match_start_overrides` / `--game-start` -> archived live sample -> Riot -> `gameCreation + loading_offset_s` (flagged `needs_review`). Adds `riot.clock_offset_s` only to Riot timestamps (in-game 0:00 is ~11s after Riot's timestamp); `live` and `estimated` starts are already true 0:00 and get no offset. A measured per-stream value in `riot.clock_offset_by_stream` overrides the global default (loading time varies by day: Day 2/3 ~11s, Day 6 ~6.3s). Merges `extra_match_ids` and every archived match whose start lands inside the VOD, and prints coverage warnings for match-data gaps.
- `core/ingest.py` — audio RMS peaks (numpy/soundfile) -> merged candidate windows.
- `core/highlights.py` — raw-timestamp kill classification (multikills within 10s, spree tiers 3/4/5/6/7/8+, shutdown, first blood) -> multiple ranked, payoff-aware VOD windows per game.
- `core/curate.py` — deterministic ranking over highlight windows (kill density + my-kills + multikill + audio peak) -> `ranked_clips.json`.
- `core/caption_engine.py` — Faster-Whisper word timestamps -> `.ass` (active-word highlight); decodes audio via ffmpeg+soundfile (no PyAV decode path).
- `core/track.py` — M5 dynamic tracking: motion-centroid (frame-diff, ffmpeg rawvideo pipe, 1fps samples) + one-euro smoothing -> clip-relative crop keyframes; builds FFmpeg piecewise-linear crop expressions. Static fallback when no samples / tracking disabled.
- `core/render.py` — 1080x1920 composition (gameplay panel + blurred bg + optional facecam/`.ass`/hook). The panel is vertically centred when the facecam is off (top-aligned only when a cam fills the bottom slot). Accepts optional `track_keyframes` for time-varying crop. Also owns output layout helpers: `clip_output_path(...)` / `vod_output_dir(...)` (layout B: `<base>/<vod-stem>/<nn>_<match_id>_<champ>/<clip>.mp4`).

## Invariants
- Never trust MP4 `creation_time`. Never silently cut when a game is outside VOD bounds (`needs_review`).
- A game start must come from a *clock*, not a guess: override / live sample / Riot; `gameCreation + offset` is an estimate and always sets `needs_review`.
- Never write caches/temp/media to `C:`.
- Reuse cached Riot match/timeline JSON (immutable).
- Render verification = ffprobe (1080x1920, duration, audio) + extracted frame.

## Config / secrets
- `config.yaml` = tunables/paths. `.env` = secrets (`RIOT_API_KEY`, optional `YOUTUBE_API_KEY`); `.env.example` committed, `.env`/`keys/` ignored.
