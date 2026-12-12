"""Minimal Riot Games Match-v5 / Account-v1 client with on-disk caching.

Matches live in two layers:

* ``cache_dir`` -- volatile, disposable cache of whatever the API returned.
* ``archive_dir`` -- permanent local archive (``core.riot_archive``), read
  *before* the network so matches that later vanish from the API (SEA data
  gaps, client history roll-off) still align and clip weeks later.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Iterable, Optional

import requests

from .riot_archive import archive_root, load_match, load_timeline, save_match, save_timeline

QUEUE_NAMES = {
    400: "Normal Draft",
    420: "Ranked Solo/Duo",
    430: "Normal Blind",
    440: "Ranked Flex",
    450: "ARAM",
    480: "Swiftplay",
    490: "Quickplay",
    700: "Clash",
}


class RiotError(RuntimeError):
    pass


class RiotClient:
    def __init__(
        self,
        api_key: str,
        platform: str = "sg2",
        routing: str = "sea",
        account_routing: str | None = None,
        cache_dir: str | Path | None = None,
        archive_dir: str | Path | None = None,
        account_puuid: str | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("RIOT_API_KEY is missing")
        self.key = api_key
        self.account_puuid = account_puuid
        self.platform = platform
        self.routing = routing
        self.account_routing = account_routing or routing
        self.cache_dir = Path(cache_dir) if cache_dir else None
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.archive_dir = archive_root(archive_dir) if archive_dir else None
        if self.archive_dir:
            self.archive_dir.mkdir(parents=True, exist_ok=True)
        self.session = requests.Session()
        self.session.headers.update({"X-Riot-Token": api_key, "Accept": "application/json"})

    # --- low level ---------------------------------------------------------
    def _get(self, url: str, params: Optional[dict] = None, retries: int = 3) -> dict:
        for _ in range(retries):
            resp = self.session.get(url, params=params, timeout=30)
            if resp.status_code == 429:
                wait = int(resp.headers.get("Retry-After", "2"))
                time.sleep(wait)
                continue
            if resp.status_code >= 400:
                raise RiotError(f"HTTP {resp.status_code} for {url}: {resp.text[:200]}")
            return resp.json()
        raise RiotError(f"Rate limited repeatedly: {url}")

    def _cache_path(self, kind: str, match_id: str) -> Optional[Path]:
        if not self.cache_dir:
            return None
        return self.cache_dir / kind / f"{match_id}.json"

    def _read_cache(self, kind: str, match_id: str) -> Optional[dict]:
        p = self._cache_path(kind, match_id)
        if p and p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
        return None

    def _write_cache(self, kind: str, match_id: str, data: dict) -> None:
        p = self._cache_path(kind, match_id)
        if p:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(data), encoding="utf-8")

    # --- endpoints ---------------------------------------------------------
    def account_by_riot_id(self, riot_id: str) -> dict:
        name, tag = riot_id.split("#", 1)
        # Account-V1 routing can differ from Match-V5 routing (e.g. SG: account
        # resolves on 'asia' but matches on 'sea'). Try the preferred value first,
        # then fall back across all regional routings.
        candidates = [self.account_routing, "asia", "europe", "americas", "sea"]
        seen: list[str] = []
        last_err: Exception | None = None
        for routing in candidates:
            if routing in seen:
                continue
            seen.append(routing)
            url = (
                f"https://{routing}.api.riotgames.com/riot/account/v1/accounts/"
                f"by-riot-id/{requests.utils.quote(name)}/{requests.utils.quote(tag)}"
            )
            try:
                return self._get(url)
            except RiotError as exc:
                last_err = exc
                continue
        raise RiotError(f"Account lookup failed on all routings {seen}: {last_err}")

    def match_ids(
        self,
        puuid: str,
        start_time: Optional[int] = None,
        end_time: Optional[int] = None,
        queue: Optional[Iterable[int] | int] = None,
        count: int = 100,
        start: int = 0,
    ) -> list[str]:
        base = (
            f"https://{self.routing}.api.riotgames.com/lol/match/v5/"
            f"matches/by-puuid/{puuid}/ids"
        )

        def fetch(q: Optional[int] = None) -> list[str]:
            params: dict = {"start": start, "count": min(count, 100)}
            if start_time:
                params["startTime"] = int(start_time)
            if end_time:
                params["endTime"] = int(end_time)
            if q is not None:
                params["queue"] = int(q)
            return self._get(base, params)

        if queue is None:
            return fetch()
        if isinstance(queue, (list, tuple, set)):
            merged: list[str] = []
            for q in queue:
                for mid in fetch(q):
                    if mid not in merged:
                        merged.append(mid)
            return merged
        return fetch(int(queue))

    def match(self, match_id: str, refresh: bool = False) -> dict:
        archived = load_match(self.archive_dir, match_id) if self.archive_dir else None
        # A client-captured match may lack a trustworthy start time; try Riot
        # once more so the archive entry gets upgraded instead of frozen.
        archived_complete = bool(
            archived
            and archived.get("info", {}).get("gameStartTimestamp")
            and archived.get("info", {}).get("gameStartSource") == "riot"
        )
        if archived is not None and archived_complete and not refresh:
            return archived
        try:
            cached = None if refresh else self._read_cache("matches", match_id)
            if cached is None:
                data = self._get(
                    f"https://{self.routing}.api.riotgames.com/lol/match/v5/matches/{match_id}"
                )
                self._write_cache("matches", match_id, data)
            else:
                data = cached
        except RiotError:
            if archived is not None:
                return archived
            raise
        if self.archive_dir:
            save_match(self.archive_dir, data, source="riot", account_puuid=self.account_puuid)
        return data

    def fetch_match(self, match_id: str, use_cache: bool = True) -> dict:
        """Fetch a match without the archive fallback.

        ``match()`` returns an archived copy when Riot fails, which is what
        playback wants.  The archiver needs the opposite: a hard failure so it
        can tell "Riot finally has this match" from "Riot still 404s it".
        """
        cached = self._read_cache("matches", match_id) if use_cache else None
        if cached is None:
            data = self._get(
                f"https://{self.routing}.api.riotgames.com/lol/match/v5/matches/{match_id}"
            )
            self._write_cache("matches", match_id, data)
        else:
            data = cached
        if self.archive_dir:
            save_match(self.archive_dir, data, source="riot", account_puuid=self.account_puuid)
        return data

    def timeline(self, match_id: str) -> dict:
        if self.archive_dir:
            archived = load_timeline(self.archive_dir, match_id)
            if archived is not None:
                return archived
        cached = self._read_cache("timelines", match_id)
        if cached is not None:
            if self.archive_dir:
                save_timeline(self.archive_dir, match_id, cached, source="riot")
            return cached
        data = self._get(f"https://{self.routing}.api.riotgames.com/lol/match/v5/matches/{match_id}/timeline")
        self._write_cache("timelines", match_id, data)
        if self.archive_dir:
            save_timeline(self.archive_dir, match_id, data, source="riot")
        return data


# --- pure helpers -----------------------------------------------------------
def game_start_epoch(match: dict) -> Optional[float]:
    """Actual in-game 0:00 as a UTC epoch (seconds). Robust across modes."""
    info = match.get("info", {})
    if info.get("gameStartTimestamp"):
        return info["gameStartTimestamp"] / 1000.0
    end = info.get("gameEndTimestamp")
    dur = info.get("gameDuration")
    if end and dur:
        return (end - dur * 1000) / 1000.0
    return None


def participant(match: dict, puuid: str) -> Optional[dict]:
    for p in match.get("info", {}).get("participants", []):
        if p.get("puuid") == puuid:
            return p
    return None


def participant_id(match: dict, puuid: str) -> Optional[int]:
    p = participant(match, puuid)
    return p.get("participantId") if p else None


def kill_events(
    timeline: dict, participant_id: Optional[int] = None, only_my_kills: bool = False
) -> list[dict]:
    out: list[dict] = []
    for frame in timeline.get("info", {}).get("frames", []):
        for ev in frame.get("events", []):
            if ev.get("type") != "CHAMPION_KILL":
                continue
            if only_my_kills and participant_id is not None and ev.get("killerId") != participant_id:
                continue
            out.append(ev)
    return out
