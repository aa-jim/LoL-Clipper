"""Align a VOD's Riot matches and print the video intervals."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.align import align_vod, save_match_map
from core.config_loader import load_config


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: python scripts/align_vod.py <vod_path> [youtube_url_or_id]")
        return 1
    cfg = load_config()
    vod = sys.argv[1]
    yt = sys.argv[2] if len(sys.argv) > 2 else None

    mm = align_vod(cfg, vod, yt)
    if not mm.games:
        print(f"No games aligned (anchor={mm.anchor_utc}, source={mm.anchor_source}).")
    for g in mm.games:
        notes = (" " + " ".join(g.notes)) if g.notes else ""
        print(
            f"  {g.match_id} {g.champion!s:<10} q={g.queue_id} "
            f"vod={g.vod_start_s:>8.1f}-{g.vod_end_s:<8.1f}s "
            f"inside={g.inside_vod} conf={g.confidence:.2f}{notes}"
        )
    print(
        f"anchor={mm.anchor_utc} src={mm.anchor_source} needs_review={mm.needs_review} "
        f"trim_start={mm.trimmed_start} trim_end={mm.trimmed_end}"
    )
    out = save_match_map(cfg, mm)
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
