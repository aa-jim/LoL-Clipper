"""Read matches/timelines from the running League client (LCU API).

The client keeps a short recent match history that Match-V5 sometimes lacks
entirely (see ``core.riot_archive`` for the SG2 example).  Talking to the
client lets us snapshot those games before they roll off.

Authentication is the standard lockfile flow:

    <LeagueClient>:<pid>:<port>:<password>:<protocol>

Requests go to ``https://127.0.0.1:<port>`` with Basic auth ``riot:<password>``
and certificate verification disabled (the client uses a self-signed cert).

Everything returned here is normalised into the Match-V5 shape so the rest of
the pipeline (``core.align`` / ``core.highlights``) does not need to know where
a match came from.
"""
from __future__ import annotations

import json
import os
import urllib3
from pathlib import Path
from typing import Any, Optional

import requests

from .champions import champion_name as resolve_champion_name

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


class LcuError(RuntimeError):
    pass


class LcuNotFound(LcuError):
    pass


def _install_roots() -> list[Path]:
    roots: list[Path] = []

    env = os.environ.get("LOL_INSTALL_DIR") or os.environ.get("LEAGUE_INSTALL_DIR")
    if env:
        roots.append(Path(env))

    programdata = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    installs = programdata / "Riot Games" / "RiotClientInstalls.json"
    try:
        data = json.loads(installs.read_text(encoding="utf-8"))
        for key in ("associated_client",):
            for path in (data.get(key) or {}):
                roots.append(Path(path))
    except (OSError, ValueError):
        pass

    roots.extend(
        [
            Path(r"D:\Games\Riot Games\League of Legends"),
            Path(r"C:\Riot Games\League of Legends"),
            Path(r"D:\Riot Games\League of Legends"),
            Path(r"C:\Program Files\Riot Games\League of Legends"),
        ]
    )
    return roots


def find_lockfile() -> Optional[Path]:
    """Return the first usable client lockfile, or None if the client is closed."""
    env = os.environ.get("LOL_LOCKFILE")
    candidates: list[Path] = [Path(env)] if env else []
    candidates.extend(root / "lockfile" for root in _install_roots())
    seen: set[Path] = set()
    for path in candidates:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        try:
            if resolved.is_file() and resolved.stat().st_size > 0:
                return resolved
        except OSError:
            continue
    return None


def parse_lockfile(path: str | Path) -> dict:
    text = Path(path).read_text(encoding="utf-8", errors="replace").strip()
    parts = text.split(":")
    if len(parts) < 5:
        raise LcuError(f"unexpected lockfile format in {path}")
    name, pid, port, password = parts[0], parts[1], parts[2], ":".join(parts[3:-1])
    protocol = parts[-1] or "https"
    return {
        "name": name,
        "pid": int(pid) if pid.isdigit() else pid,
        "port": int(port),
        "password": password,
        "protocol": protocol,
    }


class LcuClient:
    def __init__(self, lockfile: str | Path | None = None) -> None:
        path = Path(lockfile) if lockfile else find_lockfile()
        if not path:
            raise LcuError(
                "League client is not running (no lockfile). Open the client and log in, "
                "or set LOL_LOCKFILE."
            )
        self.lockfile = path
        info = parse_lockfile(path)
        self.base = f"{info['protocol']}://127.0.0.1:{info['port']}"
        self.session = requests.Session()
        self.session.auth = ("riot", info["password"])
        self.session.verify = False
        self.session.headers.update({"Accept": "application/json"})

    def close(self) -> None:
        self.session.close()

    def __enter__(self) -> "LcuClient":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # --- low level ---------------------------------------------------------
    def get(self, path: str, params: Optional[dict] = None, timeout: float = 20.0) -> Any:
        url = self.base + path
        resp = self.session.get(url, params=params, timeout=timeout)
        if resp.status_code == 404:
            raise LcuNotFound(f"LCU 404 for {path}")
        if resp.status_code >= 400:
            raise LcuError(f"LCU HTTP {resp.status_code} for {path}: {resp.text[:200]}")
        if not resp.content:
            return None
        return resp.json()

    # --- endpoints ---------------------------------------------------------
    def current_summoner(self) -> dict:
        return self.get("/lol-summoner/v1/current-summoner") or {}

    def recent_games(self, beg_index: int = 0, end_index: int = 40) -> list[dict]:
        """Recent matches from the client's match-history product endpoint."""
        data = self.get(
            "/lol-match-history/v1/products/lol/current-summoner/matches",
            params={"begIndex": int(beg_index), "endIndex": int(end_index)},
        ) or {}
        games = data.get("games")
        if isinstance(games, dict):
            return list(games.get("games") or [])
        if isinstance(games, list):
            return games
        return []

    def game(self, game_id: int | str) -> dict:
        return self.get(f"/lol-match-history/v1/games/{game_id}") or {}

    def timeline(self, game_id: int | str) -> dict:
        return self.get(f"/lol-match-history/v1/game-timelines/{game_id}")

    def gameflow_phase(self) -> str:
        data = self.get("/lol-gameflow/v1/gameflow-phase")
        return str(data).strip('"') if data is not None else ""

    def gameflow_session(self) -> dict:
        """Current gameflow session.

        The live endpoint is ``/lol-gameflow/v1/session``; an older build of
        this project used ``/lol-gameflow/v1/gameflow-session``, which simply
        404s. Try the real one first and keep the old path only as a fallback
        so this works across client patches.
        """
        for path in ("/lol-gameflow/v1/session", "/lol-gameflow/v1/gameflow-session"):
            try:
                data = self.get(path)
            except LcuNotFound:
                continue
            if isinstance(data, dict) and data:
                return data
        raise LcuNotFound("LCU gameflow session not found")

    def current_game_id(self) -> Optional[int]:
        """gameId of the game in progress/just finished, if the client knows it."""
        session = self.gameflow_session()
        game_data = session.get("gameData") or {}
        gid = game_data.get("gameId")
        if gid:
            return int(gid)
        # the session payload moves fields around between patches
        for key in ("gameId", "gameClient", "gameDodge"):
            value = session.get(key)
            if isinstance(value, dict) and value.get("gameId"):
                return int(value["gameId"])
        return None


class LiveClient:
    """The in-game Live Client Data API (plain HTTP on 127.0.0.1:2999).

    Only available while a game is running. It exposes the true in-game clock,
    which is the one signal Riot/the client do not always record -- used to pin
    the exact wall-clock start of a game so a match Riot later drops can still
    be aligned.
    """

    BASE = "http://127.0.0.1:2999/liveclientdata"

    def __init__(self, timeout: float = 5.0) -> None:
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})

    def close(self) -> None:
        self.session.close()

    def __enter__(self) -> "LiveClient":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def gamestats(self) -> dict:
        try:
            resp = self.session.get(f"{self.BASE}/gamestats", timeout=self.timeout)
        except requests.RequestException as exc:
            raise LcuError(f"live client not reachable: {exc}") from exc
        if resp.status_code >= 400:
            raise LcuError(f"live client HTTP {resp.status_code}")
        return resp.json() or {}

    def game_time(self) -> Optional[float]:
        """Seconds since in-game 0:00, or None when no game is running."""
        try:
            stats = self.gamestats()
        except LcuError:
            return None
        try:
            return float(stats.get("gameTime"))
        except (TypeError, ValueError):
            return None


# --- normalisation ----------------------------------------------------------
def _participant_stats(p: dict) -> dict:
    """Flatten legacy ``stats`` nesting into the participant object."""
    if isinstance(p.get("stats"), dict):
        merged = dict(p)
        merged.update(p["stats"])
        return merged
    return p


def normalize_game(
    game: dict,
    platform: str = "sg2",
    champion_names: Optional[dict[int, str]] = None,
    game_start_ms: Optional[int] = None,
) -> dict:
    """Convert an LCU match-history game into a Match-V5-shaped document.

    ``champion_names`` fills in names the client payload omits (it only carries
    ``championId``); ``game_start_ms`` supplies the true in-game start when it
    was captured live (the client's own ``gameStartTimestamp`` is usually None).
    """
    game_id = game.get("gameId")
    platform_id = str(game.get("platformId") or platform).upper()
    match_id = game.get("matchId") or f"{platform_id}_{game_id}"

    identities: dict[Any, dict] = {}
    for ident in game.get("participantIdentities") or []:
        identities[ident.get("participantId")] = ident.get("player") or {}

    participants: list[dict] = []
    for raw in game.get("participants") or []:
        p = _participant_stats(raw)
        pid = p.get("participantId")
        ident = identities.get(pid, {})
        puuid = p.get("puuid") or ident.get("puuid") or ident.get("currentPuuid")
        champion_name = p.get("championName") or resolve_champion_name(
            p.get("championId"), champion_names
        )
        participants.append(
            {
                "participantId": pid,
                "puuid": puuid,
                "teamId": p.get("teamId"),
                "championId": p.get("championId"),
                "championName": champion_name,
                "riotIdGameName": p.get("riotIdGameName") or ident.get("gameName") or p.get("summonerName") or ident.get("summonerName"),
                "riotIdTagline": p.get("riotIdTagline") or ident.get("tagLine") or "",
                "summonerName": p.get("summonerName") or ident.get("summonerName"),
                "kills": p.get("kills"),
                "deaths": p.get("deaths"),
                "assists": p.get("assists"),
                "win": p.get("win"),
                "teamPosition": p.get("teamPosition") or p.get("individualPosition"),
                "goldEarned": p.get("goldEarned"),
                "totalDamageDealtToChampions": p.get("totalDamageDealtToChampions"),
                "largestMultiKill": p.get("largestMultiKill"),
                "largestKillingSpree": p.get("largestKillingSpree"),
            }
        )

    info = {
        "gameId": game_id,
        "gameCreation": game.get("gameCreation"),
        "gameStartTimestamp": game.get("gameStartTimestamp") or game_start_ms,
        "gameEndTimestamp": game.get("gameEndTimestamp"),
        "gameDuration": int(game.get("gameDuration") or 0),
        "gameMode": game.get("gameMode"),
        "gameType": game.get("gameType"),
        "gameVersion": game.get("gameVersion"),
        "mapId": game.get("mapId"),
        "queueId": game.get("queueId"),
        "platformId": platform_id,
        "participants": participants,
        "source": "lcu",
    }
    metadata = {
        "matchId": match_id,
        "dataVersion": "lcu",
        "platformId": platform_id,
        "participants": [p.get("puuid") for p in participants if p.get("puuid")],
    }
    return {"metadata": metadata, "info": info}


def normalize_timeline(raw: Any) -> dict:
    """Convert whatever the LCU returns into a Match-V5 timeline document."""
    if raw is None:
        raise LcuError("empty timeline")
    if isinstance(raw, dict) and isinstance(raw.get("info"), dict) and "frames" in raw["info"]:
        return raw
    frames: Any = None
    if isinstance(raw, dict):
        if "frames" in raw:
            frames = raw["frames"]
        elif isinstance(raw.get("timeline"), dict) and "frames" in raw["timeline"]:
            frames = raw["timeline"]["frames"]
        elif "events" in raw:
            frames = [raw]
    elif isinstance(raw, list):
        frames = raw
    if frames is None:
        raise LcuError("unrecognised timeline payload")
    return {
        "metadata": {"dataVersion": "lcu"},
        "info": {"frameInterval": 60000, "frames": frames},
    }
