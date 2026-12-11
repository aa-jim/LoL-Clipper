"""Align Riot matches to a VOD timeline (M2).

Produces a map of match_id -> video interval using the YouTube stream-start
anchor and Riot's `gameStartTimestamp`. Flags trimmed/uncertain VODs for review
instead of silently producing wrong timestamps.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .config_loader import Config
from .ffmpeg_utils import ffprobe_media
from .riot_client import RiotClient, game_start_epoch, participant
from .youtube_client import get_actual_start


@dataclass
class AlignedGame:
    match_id: str
    champion: Optional[str]
    win: Optional[bool]
    queue_id: Optional[int]
    game_start_utc: str
    duration_s: float
    vod_start_s: float
    vod_end_s: float
    inside_vod: bool
    confidence: float
    notes: list[str] = field(default_factory=list)


@dataclass
class MatchMap:
    vod_path: str
    vod_duration_s: float
    anchor_utc: Optional[str]
    anchor_source: str
    games: list[AlignedGame]
    trimmed_start: bool = False
    trimmed_end: bool = False
    needs_review: bool = False


def _iso(epoch: Optional[float]) -> Optional[str]:
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


def align_vod(
    cfg: Config,
    vod_path: str | Path,
    youtube_ref: Optional[str] = None,
    puuid: Optional[str] = None,
    anchor_epoch: Optional[float] = None,
) -> MatchMap:
    vod_path = str(vod_path)
    info = ffprobe_media(cfg.ffprobe_path(), vod_path)
    vod_duration = info.get("duration") or float(cfg.get("source.duration", 0) or 0)

    # 1) anchor
    anchor_dt = None
    anchor_source = "none"
    if anchor_epoch is not None:
        anchor_dt = datetime.fromtimestamp(anchor_epoch, tz=timezone.utc)
        anchor_source = "override"
    elif youtube_ref:
        key = os.environ.get("YOUTUBE_API_KEY") or None
        anchor_dt = get_actual_start(youtube_ref, key, getattr(cfg.youtube, "anchor_mode", "auto"))
        if anchor_dt is not None:
            anchor_source = "youtube"
    if anchor_dt is None:
        return MatchMap(
            vod_path=vod_path,
            vod_duration_s=vod_duration,
            anchor_utc=None,
            anchor_source="none",
            games=[],
            needs_review=True,
        )

    anchor_ts = anchor_dt.timestamp()

    # 2) Riot client
    puuid = puuid or getattr(cfg.riot, "streamer_puuid", None)
    key = os.environ.get(cfg.riot.api_key_env, "").strip()
    if not key:
        raise RuntimeError(f"{cfg.riot.api_key_env} missing")
    if not puuid:
        riot = RiotClient(
            key,
            cfg.riot.platform,
            cfg.riot.routing,
            account_routing=getattr(cfg.riot, "account_routing", None),
            cache_dir=Path(cfg.paths.cache_dir) / "riot",
        )
        puuid = riot.account_by_riot_id(cfg.riot.streamer_riot_id)["puuid"]
    else:
        riot = RiotClient(
            key,
            cfg.riot.platform,
            cfg.riot.routing,
            account_routing=getattr(cfg.riot, "account_routing", None),
            cache_dir=Path(cfg.paths.cache_dir) / "riot",
        )

    # 3) matches within the VOD window (+/- slack)
    slack = 1800
    ids = riot.match_ids(
        puuid,
        start_time=int(anchor_ts - slack),
        end_time=int(anchor_ts + vod_duration + slack),
        queue=list(cfg.riot.queues),
        count=100,
    )

    games: list[AlignedGame] = []
    for mid in ids:
        match = riot.match(mid)
        info_m = match.get("info", {})
        gs = game_start_epoch(match)
        if gs is None:
            continue
        p = participant(match, puuid)
        dur = float(info_m.get("gameDuration", 0))
        start = gs - anchor_ts
        end = start + dur
        inside = (start >= -5) and (end <= vod_duration + 5)
        notes: list[str] = []
        conf = 0.55
        if inside:
            conf = 0.75
        else:
            notes.append("outside VOD bounds (possible trim)")
            conf = 0.35
        if start < -5:
            notes.append("starts before video")
        if end > vod_duration + 5:
            notes.append("ends after video")
        games.append(
            AlignedGame(
                match_id=mid,
                champion=(p or {}).get("championName"),
                win=(p or {}).get("win"),
                queue_id=info_m.get("queueId"),
                game_start_utc=_iso(gs) or "?",
                duration_s=dur,
                vod_start_s=round(start, 1),
                vod_end_s=round(end, 1),
                inside_vod=inside,
                confidence=conf,
                notes=notes,
            )
        )

    games.sort(key=lambda g: g.vod_start_s)
    trimmed_start = any(g.vod_start_s < -10 for g in games)
    trimmed_end = any(g.vod_end_s > vod_duration + 10 for g in games)
    needs_review = trimmed_start or trimmed_end or any(g.notes for g in games)

    return MatchMap(
        vod_path=vod_path,
        vod_duration_s=vod_duration,
        anchor_utc=anchor_dt.isoformat(),
        anchor_source=anchor_source,
        games=games,
        trimmed_start=trimmed_start,
        trimmed_end=trimmed_end,
        needs_review=needs_review,
    )


def save_match_map(cfg: Config, match_map: MatchMap, name: str = "match_map.json") -> Path:
    out = Path(cfg.paths.work_dir) / name
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {
                "vod_path": match_map.vod_path,
                "vod_duration_s": match_map.vod_duration_s,
                "anchor_utc": match_map.anchor_utc,
                "anchor_source": match_map.anchor_source,
                "trimmed_start": match_map.trimmed_start,
                "trimmed_end": match_map.trimmed_end,
                "needs_review": match_map.needs_review,
                "games": [asdict(g) for g in match_map.games],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return out
