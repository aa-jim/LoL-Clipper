"""Permanent, source-agnostic match archive.

Why this exists
---------------
Two very different retention rules can lose a match before the VOD is clipped:

* Riot Match-V5 normally keeps matches forever, but some shards have data gaps
  (e.g. ``SG2_188469632`` returns HTTP 404 even though it is in the account's
  client history).
* The League client only keeps a small recent window of matches locally
  (~20 per account) and purges older ones.

So anything we ever fetch (Riot API *or* the local League client) is written
here once, under ``<cache_dir>/riot/archive``, and read before the network on
later runs.  The archive is plain JSON + an ``index.json`` so it survives cache
cleaning, tool upgrades and offline work.

Layout::

    .cache/riot/archive/
        index.json              # fast lookup / human-readable summary
        matches/<match_id>.json # Match-V5-shaped match document
        timelines/<match_id>.json

The match documents are normalised to the Match-V5 shape regardless of source
(see ``core/lcu.py``), so every consumer keeps working unchanged.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

INDEX_VERSION = 1
LIVE_STARTS_FILE = "live_starts.json"


def archive_root(target: Any) -> Path:
    """Accept a Config, a cache dir, or an archive dir and return the root."""
    if hasattr(target, "paths"):
        return Path(target.paths.cache_dir) / "riot" / "archive"
    path = Path(target)
    # tolerate being handed either the cache dir or the archive dir
    if path.name == "archive":
        return path
    return path / "archive"


def _index_path(root: Path) -> Path:
    return root / "index.json"


def match_path(root: Path, match_id: str) -> Path:
    return root / "matches" / f"{match_id}.json"


def timeline_path(root: Path, match_id: str) -> Path:
    return root / "timelines" / f"{match_id}.json"


def _read_json(path: Path) -> Optional[dict]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    os.replace(tmp, path)


def match_id_of(match: dict) -> Optional[str]:
    meta = match.get("metadata") or {}
    return meta.get("matchId") or (str(meta["matchId"]) if meta.get("matchId") else None)


def _iso(ms: Optional[int]) -> Optional[str]:
    if not ms:
        return None
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).isoformat(timespec="seconds")


def load_match(root: Any, match_id: str) -> Optional[dict]:
    return _read_json(match_path(archive_root(root), match_id))


def load_timeline(root: Any, match_id: str) -> Optional[dict]:
    return _read_json(timeline_path(archive_root(root), match_id))


def has_match(root: Any, match_id: str) -> bool:
    return match_path(archive_root(root), match_id).exists()


def has_timeline(root: Any, match_id: str) -> bool:
    return timeline_path(archive_root(root), match_id).exists()


def load_index(root: Any) -> dict:
    root = archive_root(root)
    idx = _read_json(_index_path(root)) or {}
    if not isinstance(idx, dict):
        idx = {}
    idx.setdefault("version", INDEX_VERSION)
    idx.setdefault("matches", {})
    return idx


def live_starts_path(root: Any) -> Path:
    return archive_root(root) / LIVE_STARTS_FILE


def load_live_starts(root: Any) -> dict[str, float]:
    """``{numeric gameId: in-game 0:00 UTC epoch}`` captured from the live client."""
    raw = _read_json(live_starts_path(root)) or {}
    out: dict[str, float] = {}
    if not isinstance(raw, dict):
        return out
    for key, value in raw.items():
        try:
            out[str(key)] = float(value)
        except (TypeError, ValueError):
            continue
    return out


def set_live_start(root: Any, game_id: int | str, epoch: float) -> None:
    """Record the exact in-game 0:00 wall clock for a game."""
    path = live_starts_path(root)
    data = load_live_starts(root)
    data[str(game_id)] = round(float(epoch), 3)
    _write_json(path, data)


def get_live_start(root: Any, game_id: int | str) -> Optional[float]:
    return load_live_starts(root).get(str(game_id))


def match_id_for_game_id(game_id: int | str, platform: str = "sg2") -> str:
    return f"{str(platform).upper()}_{game_id}"


def _account_participant(match: dict, account_puuid: Optional[str]) -> Optional[dict]:
    participants = (match.get("info") or {}).get("participants") or []
    if account_puuid:
        for p in participants:
            if p.get("puuid") == account_puuid:
                return p
    return participants[0] if len(participants) == 1 else None


def _entry_for(match: dict, source: str, account_puuid: Optional[str]) -> dict:
    info = match.get("info") or {}
    if not account_puuid:
        account_puuid = (match.get("metadata") or {}).get("accountPuuid")
    p = _account_participant(match, account_puuid) or {}
    return {
        "match_id": match_id_of(match),
        "source": source,
        "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "platform": (match.get("metadata") or {}).get("platformId")
        or info.get("platformId"),
        "queue_id": info.get("queueId"),
        "champion": p.get("championName"),
        "kills": p.get("kills"),
        "deaths": p.get("deaths"),
        "assists": p.get("assists"),
        "win": p.get("win"),
        "game_start_utc": _iso(info.get("gameStartTimestamp")),
        "game_start_source": info.get("gameStartSource"),
        "duration_s": info.get("gameDuration"),
        "has_timeline": False,
    }


def _update_index(root: Path, match_id: str, entry: dict, has_timeline: Optional[bool] = None) -> None:
    idx = load_index(root)
    existing = idx["matches"].get(match_id) or {}
    if has_timeline is None:
        entry["has_timeline"] = bool(existing.get("has_timeline", entry.get("has_timeline", False)))
    else:
        entry["has_timeline"] = has_timeline
    # keep the original capture time when re-archiving
    if existing.get("captured_at") and entry.get("source") == existing.get("source"):
        entry["captured_at"] = existing["captured_at"]
    idx["matches"][match_id] = entry
    _write_json(_index_path(root), idx)


def save_match(
    root: Any,
    match: dict,
    source: str = "riot",
    account_puuid: Optional[str] = None,
) -> Optional[str]:
    """Persist one match document (Match-V5 shape) and update the index.

    Matches captured from the client have no ``gameStartTimestamp``; if a live
    client sample recorded the exact in-game start for that game, it is stamped
    into the document here so every downstream consumer sees a normal match.
    """
    root = archive_root(root)
    mid = match_id_of(match)
    if not mid:
        return None
    if account_puuid:
        match.setdefault("metadata", {})["accountPuuid"] = account_puuid
    info = match.setdefault("info", {})
    if not info.get("gameStartTimestamp"):
        live = get_live_start(root, info.get("gameId"))
        if live:
            info["gameStartTimestamp"] = int(round(live * 1000))
            info["gameStartSource"] = "live"
    elif info.get("gameStartSource") is None:
        info["gameStartSource"] = "riot"
    _write_json(match_path(root, mid), match)
    _update_index(root, mid, _entry_for(match, source, account_puuid))
    return mid


def save_timeline(root: Any, match_id: str, timeline: dict, source: str = "riot") -> None:
    root = archive_root(root)
    _write_json(timeline_path(root, match_id), timeline)
    idx = load_index(root)
    entry = idx["matches"].get(match_id)
    if entry is None:
        entry = {"match_id": match_id, "source": source}
    _update_index(root, match_id, entry, has_timeline=True)


def is_complete(root: Any, match_id: str) -> bool:
    return has_match(root, match_id) and has_timeline(root, match_id)


def needs_upgrade(entry: dict) -> bool:
    """True when a client capture still has no trustworthy start time.

    ``game_start_utc`` is filled by a live clock sample, so a client match with
    one needs nothing from Riot (which may 404 it anyway).
    """
    return entry.get("source") != "riot" and not entry.get("game_start_utc")


def touch_entry(root: Any, match_id: str, **fields: Any) -> None:
    """Merge bookkeeping fields into one index entry (no-op if unknown)."""
    idx = load_index(root)
    entry = idx["matches"].get(match_id)
    if entry is None:
        return
    entry.update(fields)
    idx["matches"][match_id] = entry
    _write_json(_index_path(archive_root(root)), idx)


def entries_in_window(root: Any, start_epoch: float, end_epoch: float) -> list[dict]:
    """Archived matches whose in-game start falls inside ``[start, end]``."""
    out: list[dict] = []
    for entry in list_entries(root):
        raw = entry.get("game_start_utc")
        if not raw:
            continue
        try:
            ts = datetime.fromisoformat(raw).timestamp()
        except (TypeError, ValueError):
            continue
        if start_epoch <= ts <= end_epoch:
            out.append(entry)
    return out


def list_entries(root: Any) -> list[dict]:
    idx = load_index(root)
    return sorted(
        idx["matches"].values(),
        key=lambda e: e.get("game_start_utc") or "",
    )


def import_cache(cfg: Any) -> dict:
    """Copy any existing volatile ``.cache/riot`` matches/timelines into the archive.

    Used once to migrate data fetched before the archive existed.  Returns a
    small summary ``{"matches": n, "timelines": n, "indexed": n}``.
    """
    cache = Path(cfg.paths.cache_dir) / "riot"
    root = archive_root(cfg)
    account_puuid = getattr(getattr(cfg, "riot", None), "streamer_puuid", None)
    summary = {"matches": 0, "timelines": 0, "indexed": 0, "skipped": 0}
    for kind, saver in (("matches", None), ("timelines", None)):
        src_dir = cache / kind
        if not src_dir.is_dir():
            continue
        for path in sorted(src_dir.glob("*.json")):
            mid = path.stem
            if kind == "matches":
                if has_match(root, mid):
                    summary["skipped"] += 1
                    continue
                data = _read_json(path)
                if not data:
                    continue
                if save_match(root, data, source="riot", account_puuid=account_puuid):
                    summary["matches"] += 1
                    summary["indexed"] += 1
            else:
                if has_timeline(root, mid):
                    summary["skipped"] += 1
                    continue
                data = _read_json(path)
                if not data:
                    continue
                save_timeline(root, mid, data, source="riot")
                summary["timelines"] += 1
    return summary
