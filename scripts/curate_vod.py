"""Rank highlight candidates for a VOD (M4, now spree/multikill-aware via core.highlights)."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.align import align_vod
from core.config_loader import load_config
from core.curate import curate_vod, save_ranked
from core.riot_client import RiotClient


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("vod")
    ap.add_argument("youtube", nargs="?", default=None)
    ap.add_argument("--window", type=float, default=45.0)
    ap.add_argument("--max-per-game", type=int, default=4,
                    help="max non-overlapping highlights considered per game (spree/multikill-aware)")
    args = ap.parse_args()

    cfg = load_config()
    mm = align_vod(cfg, args.vod, args.youtube)
    games = [g for g in mm.games if g.inside_vod]
    if not games:
        print("No fully-inside games.")
        return 1

    key = os.environ.get(cfg.riot.api_key_env, "").strip()
    riot = RiotClient(
        key, cfg.riot.platform, cfg.riot.routing,
        account_routing=getattr(cfg.riot, "account_routing", None),
        cache_dir=Path(cfg.paths.cache_dir) / "riot",
    )
    clips = curate_vod(cfg, args.vod, games, riot, cfg.riot.streamer_puuid,
                       window_s=args.window, max_per_game=args.max_per_game)
    for i, c in enumerate(clips, 1):
        label = f" [{c.best_label}]" if c.best_label and c.best_label.lower() != "kill" else ""
        review = " NEEDS_REVIEW" if c.notes else ""
        print(
            f"{i}. score={c.score:>5}{label} {c.match_id} {c.champion!s:<9} "
            f"kills={c.kills_in_window} my={c.my_kills_in_window} multi={c.multikill} "
            f"vod={c.start_s:.0f}-{c.end_s:.0f}s audio={c.audio_peak_rms}  {c.reasons}{review}"
        )
    out = save_ranked(cfg, clips)
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())