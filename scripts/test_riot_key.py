"""Verify the Riot API key and print recent matches (no secrets echoed)."""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config_loader import load_config
from core.riot_client import QUEUE_NAMES, RiotClient, game_start_epoch, participant


def main() -> int:
    cfg = load_config()
    key = os.environ.get("RIOT_API_KEY", "").strip()
    if not key:
        print("ERROR: RIOT_API_KEY missing (check .env)")
        return 1

    cache = Path(cfg.paths.cache_dir) / "riot"
    account_routing = getattr(cfg.riot, "account_routing", None)
    riot = RiotClient(
        key, cfg.riot.platform, cfg.riot.routing, account_routing=account_routing, cache_dir=cache
    )
    try:
        acc = riot.account_by_riot_id(cfg.riot.streamer_riot_id)
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: account lookup failed: {exc}")
        return 1

    puuid = acc["puuid"]
    print(f"Riot ID : {acc.get('gameName')}#{acc.get('tagLine')}")
    print(f"PUUID   : {puuid[:10]}...")
    print(f"Shard   : {cfg.riot.platform} / routing {cfg.riot.routing}")

    ids = riot.match_ids(puuid, queue=cfg.riot.queues, count=2)
    print(f"Recent matches: {len(ids)}")
    for mid in ids[:6]:
        m = riot.match(mid)
        info = m.get("info", {})
        p = participant(m, puuid)
        gs = game_start_epoch(m)
        when = (
            datetime.fromtimestamp(gs, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            if gs
            else "?"
        )
        q = info.get("queueId")
        print(
            f"  {mid} q={q}({QUEUE_NAMES.get(q, '?')}) start={when} "
            f"dur={round(info.get('gameDuration', 0) / 60, 1)}m "
            f"champ={p.get('championName') if p else '?'} "
            f"win={p.get('win') if p else '?'}"
        )

    # verify timeline kill events for the newest match
    if ids:
        tl = riot.timeline(ids[0])
        kills = sum(
            1
            for f in tl.get("info", {}).get("frames", [])
            for e in f.get("events", [])
            if e.get("type") == "CHAMPION_KILL"
        )
        print(f"Timeline kill events (newest): {kills}")
    print("RIOT KEY OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
