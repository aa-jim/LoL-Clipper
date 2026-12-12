"""Diagnostic: dump raw Riot kill events + find_highlights() output per game.

Usage:
  python scripts/debug_highlights.py "<vod>" <youtube_id> [--window 45]

Prints, for every aligned (inside_vod) game:
  - every CHAMPION_KILL event involving the streamer, with the RAW Riot fields
    (killStreakLength, multiKillLength, killType, bounty) exactly as returned
    by the API -- so we can see if Riot is actually sending them.
  - how classify_my_kills() labeled each one.
  - how _cluster_my_kills() grouped them (this is usually where things go
    wrong: a spree can get split into isolated single-kill clusters if
    merge_gap_s is too small for how spread out the kills were).
  - the final find_highlights() output (what the CLI/GUI would actually use).

No files are written; this is read-only against the Riot cache.
"""
from __future__ import annotations

import os
import sys
import argparse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.align import align_vod
from core.config_loader import load_config
from core.riot_client import RiotClient, participant, participant_id, kill_events
from core.highlights import classify_my_kills, _cluster_my_kills, find_highlights


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("vod")
    ap.add_argument("youtube", nargs="?", default=None)
    ap.add_argument("--window", type=float, default=45.0)
    ap.add_argument("--merge-gap-s", type=float, default=12.0,
                    help="try overriding this to see if clustering changes")
    args = ap.parse_args()

    cfg = load_config()
    key = os.environ.get(cfg.riot.api_key_env, "").strip()
    riot = RiotClient(
        key, cfg.riot.platform, cfg.riot.routing,
        account_routing=getattr(cfg.riot, "account_routing", None),
        cache_dir=Path(cfg.paths.cache_dir) / "riot",
    )
    puuid = cfg.riot.streamer_puuid

    mm = align_vod(cfg, args.vod, args.youtube)
    print(f"anchor={mm.anchor_utc} src={mm.anchor_source} needs_review={mm.needs_review}")
    print(f"games found (any): {len(mm.games)}")
    for g in mm.games:
        print(f"  {g.match_id} {g.champion!s:<10} inside_vod={g.inside_vod} "
              f"vod={g.vod_start_s:.1f}-{g.vod_end_s:.1f}s notes={g.notes}")

    games = [g for g in mm.games if g.inside_vod]
    print(f"\ninside_vod games: {len(games)}\n{'='*100}")

    for g in games:
        match = riot.match(g.match_id)
        timeline = riot.timeline(g.match_id)
        champ = (participant(match, puuid) or {}).get("championName")
        pid = participant_id(match, puuid)
        print(f"\n--- {g.match_id} | {champ} | my participantId={pid} | "
              f"vod_window={g.vod_start_s:.1f}-{g.vod_end_s:.1f}s ---")

        all_kills = kill_events(timeline)
        my_raw = [e for e in all_kills if e.get("killerId") == pid]
        print(f"total CHAMPION_KILL events in timeline: {len(all_kills)}")
        print(f"events where killerId == me: {len(my_raw)}")

        print("\nRAW killer==me events (timestamp_s, killType, multiKillLength, "
              "killStreakLength, bounty, all_keys):")
        for e in sorted(my_raw, key=lambda x: x.get("timestamp", 0)):
            t = e.get("timestamp", 0) / 1000.0
            print(f"  t={t:8.1f}s killType={e.get('killType')!r:22s} "
                  f"multiKillLength={e.get('multiKillLength')!r:6s} "
                  f"killStreakLength={e.get('killStreakLength')!r:6s} "
                  f"bounty={e.get('bounty')!r:6s} keys={sorted(e.keys())}")

        classified = classify_my_kills(all_kills, pid)
        print(f"\nclassify_my_kills() -> {len(classified)} classified kills:")
        for k in classified:
            print(f"  t={k.t:8.1f}s kind={k.kind:12s} label={k.label:14s} value={k.value:5.1f} hold_s={k.hold_s}")

        clusters = _cluster_my_kills(classified, merge_gap_s=args.merge_gap_s)
        print(f"\n_cluster_my_kills(merge_gap_s={args.merge_gap_s}) -> {len(clusters)} cluster(s):")
        for i, c in enumerate(clusters):
            span = c[-1].t - c[0].t if len(c) > 1 else 0.0
            labels = [k.label for k in c]
            print(f"  cluster {i}: {len(c)} kill(s), span={span:.1f}s, t_range=[{c[0].t:.1f}, {c[-1].t:.1f}], labels={labels}")

        highlights = find_highlights(
            match, timeline, puuid, g.vod_start_s, g.vod_end_s,
            window_s=args.window, merge_gap_s=args.merge_gap_s, max_per_game=10,
        )
        print(f"\nfind_highlights() final output -> {len(highlights)} highlight(s):")
        for h in highlights:
            print(f"  value={h.value:6.2f} best={h.best_label:14s} vod={h.start_s:.1f}-{h.end_s:.1f}s "
                  f"my_kills={h.my_kills_in_window} tags={h.tags} notes={h.notes}")
        print("=" * 100)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())