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
from typing import Any, Optional

from .config_loader import Config, as_mapping
from .ffmpeg_utils import ffprobe_media
from .riot_archive import archive_root, entries_in_window, list_entries, load_match
from .riot_client import RiotClient, game_start_epoch, participant
from .youtube_client import get_actual_start, parse_video_id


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
    clock_offset_s: float = 0.0
    coverage_warnings: list[str] = field(default_factory=list)


def _iso(epoch: Optional[float]) -> Optional[str]:
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


def _stream_clock_offset(cfg: Config, youtube_ref: Optional[str]) -> Optional[float]:
    """Per-stream clock offset (``riot.clock_offset_by_stream[<video id>]``).

    Loading time varies between streams (Day 2/3 measured ~11s, Day 6 ~6.3s),
    so a per-VOD value beats the global constant when one has been measured
    from the HUD clock.
    """
    if not youtube_ref:
        return None
    try:
        video_id = parse_video_id(youtube_ref)
    except ValueError:
        return None
    mapping = as_mapping(getattr(cfg.riot, "clock_offset_by_stream", None))
    raw = mapping.get(video_id)
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _parse_start_override(value: Any) -> Optional[float]:
    """Accept an ISO timestamp, an epoch (seconds or ms), or VOD seconds."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number / 1000.0 if number > 1e11 else number
    text = str(value).strip()
    try:
        number = float(text)
    except ValueError:
        pass
    else:
        return number / 1000.0 if number > 1e11 else number
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def align_vod(
    cfg: Config,
    vod_path: str | Path,
    youtube_ref: Optional[str] = None,
    puuid: Optional[str] = None,
    anchor_epoch: Optional[float] = None,
    clock_offset_s: Optional[float] = None,
    extra_match_ids: Optional[list[str]] = None,
    game_start_overrides: Optional[dict[str, Any]] = None,
    vod_start_overrides: Optional[dict[str, float]] = None,
) -> MatchMap:
    vod_path = str(vod_path)
    info = ffprobe_media(cfg.ffprobe_path(), vod_path)
    vod_duration = info.get("duration") or float(cfg.get("source.duration", 0) or 0)

    # The in-game clock starts ~10-12s after Riot's `gameStartTimestamp`
    # (loading/connection time), so naive mapping is always a few seconds
    # early and clips cut the payoff. An explicit caller value wins, then a
    # measured per-stream offset, then the global config default.
    if clock_offset_s is None:
        stream_offset = _stream_clock_offset(cfg, youtube_ref)
        clock_offset_s = (
            stream_offset
            if stream_offset is not None
            else getattr(cfg.riot, "clock_offset_s", None)
        )
    try:
        clock_offset_s = float(clock_offset_s or 0.0)
    except (TypeError, ValueError):
        clock_offset_s = 0.0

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
    riot = RiotClient(
        key,
        cfg.riot.platform,
        cfg.riot.routing,
        account_routing=getattr(cfg.riot, "account_routing", None),
        cache_dir=Path(cfg.paths.cache_dir) / "riot",
        archive_dir=archive_root(cfg),
        account_puuid=puuid,
    )
    if not puuid:
        puuid = riot.account_by_riot_id(cfg.riot.streamer_riot_id)["puuid"]
        riot.account_puuid = puuid

    # 3) matches within the VOD window (+/- slack)
    slack = 1800
    ids = riot.match_ids(
        puuid,
        start_time=int(anchor_ts - slack),
        end_time=int(anchor_ts + vod_duration + slack),
        queue=list(cfg.riot.queues),
        count=100,
    )

    # Explicit match ids (config `riot.extra_match_ids` / CLI `--match-id`) are
    # merged in so archived or hand-supplied matches that Riot's index omits
    # can still be aligned.
    extra_ids = list(extra_match_ids or [])
    extra_ids.extend(getattr(cfg.riot, "extra_match_ids", None) or [])
    for mid in extra_ids:
        mid = str(mid).strip()
        if mid and mid not in ids:
            ids.append(mid)

    # Anything already archived inside the VOD window is aligned too: the
    # archive is the durable record, and Riot's by-puuid index is exactly what
    # drops matches (SG2_188469632).
    archive = archive_root(cfg)
    for entry in entries_in_window(
        archive, anchor_ts - slack, anchor_ts + vod_duration + slack
    ):
        mid = str(entry.get("match_id") or "").strip()
        if mid and mid not in ids:
            ids.append(mid)

    # Start-time overrides: config `riot.match_start_overrides` {match_id: ISO},
    # plus whatever the CLI passed (already epoch seconds).
    overrides: dict[str, float] = {}
    for mid, value in as_mapping(getattr(cfg.riot, "match_start_overrides", None)).items():
        parsed = _parse_start_override(value)
        if parsed is not None:
            overrides[str(mid)] = parsed
    for mid, value in (game_start_overrides or {}).items():
        parsed = _parse_start_override(value)
        if parsed is not None:
            overrides[str(mid)] = parsed
    # `--game-start MATCH_ID=VOD_SECONDS`: the VOD time where that game's
    # in-game 0:00 appears, converted once the anchor is known.
    for mid, vod_seconds in (vod_start_overrides or {}).items():
        try:
            overrides[str(mid)] = anchor_ts + float(vod_seconds) - clock_offset_s
        except (TypeError, ValueError):
            continue

    # Overrides also *discover* matches whose start Riot never recorded, as long
    # as that start lands inside this VOD.
    for mid, start_epoch in overrides.items():
        if mid in ids:
            continue
        if -slack <= (start_epoch - anchor_ts + clock_offset_s) <= vod_duration + slack:
            ids.append(mid)

    # Also sweep archived matches that lack a start time but whose
    # gameCreation falls inside the VOD window. Riot's by-puuid index can
    # omit these (SG2_188469632), so the archive is the only record.
    loading_offset = float(getattr(cfg.riot, "loading_offset_s", 60.0) or 60.0)
    for entry in list_entries(archive):
        mid = str(entry.get("match_id") or "").strip()
        if not mid or mid in ids:
            continue
        # matches that already have a start time are handled by entries_in_window
        if entry.get("game_start_utc"):
            continue
        doc = load_match(archive, mid)
        if not doc:
            continue
        creation = (doc.get("info") or {}).get("gameCreation")
        if not creation:
            continue
        est_start = creation / 1000.0 + loading_offset
        if anchor_ts - slack <= est_start <= anchor_ts + vod_duration + slack:
            ids.append(mid)

    games: list[AlignedGame] = []
    for mid in ids:
        try:
            match = riot.match(mid)
        except Exception as exc:  # noqa: BLE001 - one bad id must not kill the VOD
            print(f"  WARN skipping {mid}: {str(exc).split(':')[0]}")
            continue
        info_m = match.get("info", {})
        notes: list[str] = []
        gs = game_start_epoch(match)
        # Where the start came from decides the offset: `live` (captured from
        # the in-game clock) and `estimated` (gameCreation + loading_offset)
        # are already true in-game 0:00, so they must NOT get clock_offset_s
        # added on top. Riot's gameStartTimestamp is the loading-screen end and
        # does need it.
        start_source = str(info_m.get("gameStartSource") or "riot")
        if mid in overrides:
            gs = overrides[mid]
            start_source = "override"
        elif gs is None:
            creation = info_m.get("gameCreation")
            if creation:
                gs = creation / 1000.0 + loading_offset
                start_source = "estimated"
                notes.append(
                    f"start estimated from gameCreation +{loading_offset:.0f}s "
                    f"(+/-30s); verify with probe_game_start.py"
                )
        if gs is None:
            print(f"  WARN skipping {mid}: no usable game start")
            continue
        p = participant(match, puuid)
        dur = float(info_m.get("gameDuration", 0))
        effective_offset = 0.0 if start_source in ("live", "estimated") else clock_offset_s
        start = gs - anchor_ts + effective_offset
        end = start + dur
        inside = (start >= -5) and (end <= vod_duration + 5)
        if inside:
            conf = 0.75 if start_source == "riot" else 0.6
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

    # 4) coverage report: large stretches of VOD with no Riot match are a sign
    # of a data gap (missing match) or an edited VOD. Warn instead of silently
    # clipping nothing / the wrong game.
    coverage_warnings: list[str] = []
    min_gap = 480.0
    inside = [g for g in games if g.inside_vod]
    if inside and inside[0].vod_start_s > min_gap:
        coverage_warnings.append(
            f"no Riot match covers VOD 0-{inside[0].vod_start_s:.0f}s "
            f"({inside[0].vod_start_s:.0f}s gap)"
        )
    for prev, nxt in zip(inside, inside[1:]):
        gap = nxt.vod_start_s - prev.vod_end_s
        if gap > min_gap:
            coverage_warnings.append(
                f"no Riot match covers VOD {prev.vod_end_s:.0f}-{nxt.vod_start_s:.0f}s "
                f"({gap:.0f}s gap)"
            )
    if inside and vod_duration - inside[-1].vod_end_s > min_gap:
        coverage_warnings.append(
            f"no Riot match covers VOD {inside[-1].vod_end_s:.0f}-{vod_duration:.0f}s "
            f"({vod_duration - inside[-1].vod_end_s:.0f}s gap)"
        )
    for warning in coverage_warnings:
        print(f"  WARNING: {warning}")
    if coverage_warnings:
        needs_review = True

    return MatchMap(
        vod_path=vod_path,
        vod_duration_s=vod_duration,
        anchor_utc=anchor_dt.isoformat(),
        anchor_source=anchor_source,
        games=games,
        trimmed_start=trimmed_start,
        trimmed_end=trimmed_end,
        needs_review=needs_review,
        clock_offset_s=round(clock_offset_s, 2),
        coverage_warnings=coverage_warnings,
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
                "clock_offset_s": match_map.clock_offset_s,
                "coverage_warnings": match_map.coverage_warnings,
                "games": [asdict(g) for g in match_map.games],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return out
