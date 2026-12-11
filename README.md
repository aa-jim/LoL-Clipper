# LoL Auto-Shorts

Turns long League of Legends stream VODs into 30–60s vertical **1080×1920** YouTube
Shorts automatically. CPU-only. Riot Match-v5 + timeline drive the timing and the
clip choice, so cuts land on real fights instead of guesses.

## Storage policy

- **Code + caches + temp:** `D:\Projects\LoL-Editor` (`.cache/`, `temp/`)
- **Media in/out:** `E:\LoL-VODs`, `E:\LoL-Shorts`
- **C: is left untouched.** `core/config_loader.apply_env()` redirects `TMP/TEMP`,
  pip, HF, Gradio, torch and yt-dlp caches onto D: for the process tree.

## Status

| Milestone | State |
|-----------|-------|
| M0 environment (venv, ffmpeg/libass, config, secrets) | done |
| M1 audio-hype ingest | module done (`core/ingest.py`) |
| M2 Riot match ↔ VOD alignment | done, verified on Day 3 VOD |
| M3 static vertical render + hook banner | done, verified |
| M3 captions (Faster-Whisper) | done (tiny/int8 CPU, skips no-speech windows) |
| M4 AI curator | done (deterministic ranking, `core/curate.py`) |
| M5 dynamic champion/long-range tracking | done (motion-centroid + one-euro smoothing; static fallback) |
| M6 CLI + Gradio GUI | done (`scripts/cli.py`, `scripts/gui.py`) |

## Quick start

```powershell
# from D:\Projects\LoL-Editor, venv already at .venv
.\.venv\Scripts\python.exe scripts\test_riot_key.py
.\.venv\Scripts\python.exe scripts\align_vod.py "E:\...\vod.mp4" <youtube_id>
.\.venv\Scripts\python.exe scripts\make_short.py "E:\...\vod.mp4" <youtube_id>
```

`make_short.py` aligns the VOD, fetches each game's timeline, picks the densest
champion-kill cluster, and renders one Short (add `--all` for every game,
`--window 55` to change length).

## How timing works

```
video_time = (gameStartTimestamp - streamAnchor)/1000 + game_time
```

- **Anchor** = YouTube `startTimestamp` (page scrape) or `actualStartTime` (API).
- **Game start** = Riot `gameStartTimestamp`.
- Negative offsets are allowed; trimmed VODs are flagged `needs_review=True`
  instead of silently mis-cut.

## Layout

- 1080×1420 tight gameplay crop, native source pixels (panel-aspect crop, no blind 9:16)
- bottom 1080×500: facecam if configured, else blurred gameplay fill
- optional `.ass` captions and a hook banner (`hook_banner_seconds`)

## Config / secrets

- `config.yaml` — all tunables (paths, queues, ROIs, layout, encoder).
- `.env` — secrets (`RIOT_API_KEY`, optional `YOUTUBE_API_KEY`). Git-ignored.
  `keys/` is also git-ignored.

## Scripts

| Script | Purpose |
|--------|---------|
| `scripts/test_riot_key.py` | verify key, list recent matches |
| `scripts/test_youtube.py` | resolve a VOD's stream-start anchor |
| `scripts/inspect_vod.py` | probe resolution/fps/duration |
| `scripts/check_space.py` | guard E:/D: free space before a run |
| `scripts/align_vod.py` | map Riot games onto VOD intervals |
| `scripts/ingest_vod.py` | audio-hype candidate windows |
| `scripts/render_test.py` | quick vertical render probe |
| `scripts/make_short.py` | **end-to-end** short from a VOD |

## Notes / gotchas

- Account-V1 resolves on `asia`; Match-V5 for SG2 resolves on `sea`. The client
  handles this split (`account_routing`).
- Match-V5 `queue` takes a single int; the client fans out per queue and dedupes.
- MP4 `creation_time` is unreliable (download/re-export time) — always use the
  YouTube anchor.
- Recent matches are all Swiftplay with repeated champions; time + kill-event
  correlation is the reliable fingerprint, not champion identity.
