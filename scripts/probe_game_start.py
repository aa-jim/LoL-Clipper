"""Work out a game's exact in-game 0:00 from a single VOD frame.

Use this for matches Riot has no start time for (the client only stores
``gameCreation``, which is the end of champ select and can be 20-110s early).
The in-game HUD clock is authoritative: read it on any frame, subtract it from
the frame's VOD timestamp, and you have 0:00 to the second.

Examples
--------
    # read the clock yourself from a cropped, upscaled frame
    python scripts/probe_game_start.py --vod "E:\\...\\Day 2.mp4" --at 1900

    # ...then let it do the maths (2:35 shown at VOD 1900s -> 0:00 at 1745s)
    python scripts/probe_game_start.py --vod "...Day 2.mp4" --at 1900 --clock 2:35

    # with the YouTube anchor, also print the ready-to-paste config override
    python scripts/probe_game_start.py --vod "...Day 2.mp4" --youtube bPH7VatSZtw \
        --match-id SG2_188469632 --at 1900 --clock 2:35

The printed line goes under ``riot.match_start_overrides`` in config.yaml, or
straight into the CLI as ``--game-start MATCH_ID=1745``.
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.align import _stream_clock_offset
from core.config_loader import load_config
from core.ffmpeg_utils import run
from core.youtube_client import get_actual_start

# The in-game clock sits in the top-right HUD; this box also includes the team
# score so the crop is easy to sanity-check.
DEFAULT_CROP = "340:70:1580:0"


def _parse_clock(text: str) -> float:
    """``2:35`` / ``12:35`` / ``95`` -> seconds."""
    text = text.strip()
    if ":" in text:
        minutes, _, seconds = text.partition(":")
        return int(minutes) * 60 + int(seconds)
    return float(text)


def main() -> int:
    parser = argparse.ArgumentParser(description="Find a game's exact in-game 0:00 from the VOD clock")
    parser.add_argument("--vod", required=True, help="Path to the VOD mp4")
    parser.add_argument("--at", type=float, required=True, help="VOD timestamp (seconds) of the frame you will read")
    parser.add_argument("--clock", default=None, help="HUD clock on that frame, e.g. 2:35 or 12:35")
    parser.add_argument("--youtube", default=None, help="YouTube URL/ID (for the ISO override)")
    parser.add_argument("--match-id", default=None, help="Match id for the ready-to-paste override")
    parser.add_argument("--crop", default=DEFAULT_CROP, help=f"HUD clock crop (default {DEFAULT_CROP})")
    parser.add_argument("--zoom", type=int, default=4, help="Upscale factor for the clock crop (default 4)")
    parser.add_argument("--out", default=None, help="Output image path (default temp/probe_clock_<at>.png)")
    args = parser.parse_args()

    cfg = load_config()
    vod = str(args.vod)
    out = Path(args.out or (Path(cfg.paths.work_dir) / f"probe_clock_{int(args.at)}.png"))
    out.parent.mkdir(parents=True, exist_ok=True)
    run(
        [
            cfg.ffmpeg_path(), "-v", "error", "-y",
            "-ss", f"{args.at:.3f}", "-i", vod, "-frames:v", "1",
            "-vf", f"crop={args.crop},scale=iw*{args.zoom}:-1:flags=lanczos",
            str(out),
        ]
    )
    print(f"clock frame: {out}  (VOD {args.at:.1f}s)")

    if not args.clock:
        print("Read the clock in that image, then re-run with --clock M:SS")
        return 0

    clock_s = _parse_clock(args.clock)
    start = args.at - clock_s
    print(f"clock {args.clock} = {clock_s:.0f}s at VOD {args.at:.1f}s")
    print(f"in-game 0:00 -> VOD {start:.1f}s")

    if args.match_id:
        print(f"CLI:  --game-start {args.match_id}={start:.0f}")

    if args.youtube:
        key = os.environ.get("YOUTUBE_API_KEY") or None
        anchor = get_actual_start(args.youtube, key, getattr(cfg.youtube, "anchor_mode", "auto"))
        if anchor is None:
            print("WARN: could not resolve the YouTube stream start; no ISO override printed")
            return 0
        offset = _stream_clock_offset(cfg, args.youtube)
        if offset is None:
            offset = float(getattr(cfg.riot, "clock_offset_s", 0.0) or 0.0)
        game_start = anchor.timestamp() + (start - offset)
        iso = datetime.fromtimestamp(game_start, tz=timezone.utc).isoformat(timespec="seconds")
        print(f"anchor {anchor.isoformat()} (clock_offset {offset:+.1f}s)")
        print(f"in-game 0:00 UTC = {iso}")
        if args.match_id:
            print(f"config.yaml -> riot.match_start_overrides: {{ {args.match_id}: \"{iso}\" }}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
