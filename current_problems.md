# Current Problems

Track the active quality issues. Solve 1 by 1.

## 1. Long-range champ framing is poor (even with tracking off)
- **Status:** DONE (implemented, needs user visual confirmation on Xerath clip)
- **Problem:** Static center crop is too narrow/wrong for long-range champs like Xerath; important action/targets end up out of frame.
- **Fix:** Added `crop_mode` (`center`/`medium`/`wide`). `wide` uses a 1080x1080 gameplay panel so the full 1920 source width is visible (best for long-range). Wired into config + CLI (`--crop-mode`) + GUI dropdown.
- **Verified:** `cli.py render ... --crop-mode wide --no-tracking --window 10` produced `temp/widetest/SG2_189087967_Xerath_10s.mp4` (1080x1920, 10s, h264, audio). Frame extracted `temp/widetest/frame_5s.jpg`.
- **How to use:** CLI `--crop-mode wide` or GUI Crop mode = `wide`.

## 2. Clip timing misses the payoff
- **Status:** DONE (implemented)
- **Problem:** Clips often start too early and end right before the callout/moment lands (e.g. "Double kill", "Triple kill", "Ace").
- **Fix:** `pick_highlight()` now anchors window end to last kill in cluster (prefers my last involvement) + `post_roll_s` (default 7s) so callout/aftermath is included; keeps pre-roll for context.
- **Verified:** compile OK; window selection recomputed on Day 3 (Xerath clip now 6192.55-6237.55s with 7s post-roll logic). Needs user visual confirmation on a known multikill/ace clip.
- **How to use:** automatic (default post-roll 7s).

## 3. Too few / low-value highlights (missing spree moments)
- **Status:** DONE (implemented)
- **Problem:** Only ~1 clip per aligned game (so "top 5" can still return 2). Misses big moments like dominating/rampage/legendary/spree sequences.
- **Fix:** Added `pick_highlights()` (multi-candidate per game) using multiple densest clusters + my multikill/spree anchors, deduped overlap. `curate_vod()`/CLI now support `--per-game N` (curate default 3, render default 1 but can be increased).
- **Verified:** Day 3 curate with `--per-game 2 --top 10` returned 8 distinct candidates (2 per game), including extra multikill/spree windows.
- **How to use:** `cli.py render ... --top 5 --per-game 2` or `cli.py curate ... --per-game 3`.

## 4. No compilation output
- **Status:** DONE (implemented)
- **Problem:** Can only render separate clips; no option to stitch multiple highlight parts into one merged compilation video.
- **Fix:** Added `core/compile.py` (`concat_videos`) and CLI flags `--compilation` / `--compilation-name` to merge rendered clips into one output (re-encoded for consistent format).
- **Verified:** Concatenated 2x10s clips -> `temp/comp_test.mp4` (1080x1920, 20.03s, h264, audio) PASS.
- **How to use:** `cli.py render ... --top 5 --per-game 2 --compilation --compilation-name my_comp.mp4`

## 5. Day 2 19/3/2 Caitlyn game missing from Riot Match-V5
- **Status:** FIXED
- **Problem:** `SG2_188469632` is in the client history but Match-V5 returns 404 on every routing, so only 2 of 3 games could align.
- **Fix:** permanent archive (`core/riot_archive.py`, write-through in `RiotClient`) + `core/lcu.py` + `scripts/archive_matches.py` (one-shot or `--watch`). `--match-id`/`riot.extra_match_ids` align archived ids. Exact start from the VOD HUD clock via `scripts/probe_game_start.py`, stored in `riot.match_start_overrides` (or `--game-start`).
- **Verified:** client capture archived match + 70-event timeline; `align` on Day 2 now returns 3/3 games (`1745.0–3413.0s` for this one) with no coverage gap; two rendered 45s clips show `TRIPLE KILL!` / `SHUT DOWN!` inside the frames.
- **How to use:** nothing to do for this VOD. For any future game Riot drops: `archive_matches.py --match-id <id>` while the client is open, then `probe_game_start.py --at <vod_s> --clock M:SS` and paste the override (or pass `--game-start <id>=<vod_s>`).

## 6. Clips were ~10–11s early and cut the payoff
- **Status:** FIXED
- **Problem:** Riot `gameStartTimestamp` maps to VOD ~11s before the in-game 0:00 clock; clips started early and ended before the callout.
- **Fix:** `riot.clock_offset_s: 11.0` wired into `core/align.py` (+ `--clock-offset`).
- **Verified:** `temp/verify_timing/...DoubleKill_45s.mp4` frame at 24s shows the `DOUBLE KILL!` banner.

## 7. Riot kill fields are empty/broken
- **Status:** FIXED
- **Problem:** `killType`/`multiKillLength`/`killStreakLength` are None/stuck, so every kill was plain “Kill”.
- **Fix:** classification rebuilt from raw timestamps (10s multikills, spree tiers 3/4/5/6/7/8+, shutdown, first blood).
- **Verified:** Day 2 curate returns `Double Kill` for 1066.6s / 736.6s / 1051.9s / 1488.3s and `Killing Spree` for 1613.1s.

## 8. `wide` mode leaves a large blurred band, and its name overpromises
- **Status:** OPEN (needs a decision)
- **Problem:** The gameplay panel is overlaid at the top of the 1080x1920 frame, leaving the bottom reserved for facecam/captions. With `wide` (1080x1080 panel) and facecam + captions off, ~840px (44%) of the frame is a blurred slab. `wide` also only shows 1080 of the 1920 source pixels (56% width), so a real "full width" mode does not exist yet.
- **Evidence:** `temp/verify_g2/*.jpg` — gameplay ends around 2/3 of the frame height with a hard edge, then blur.
- **Options:** (a) centre the panel when facecam is off, (b) add a true `full` mode (1920-wide source into a 1080x607 panel, more blur but full width), (c) crop taller for `wide` (e.g. 1080x1350 of source, 70% width), (d) leave as is for facecam/caption layouts.
- **Next:** pick one with the user; (a) is the cheapest visual win, (b)+(c) change framing.
