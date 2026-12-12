"""Champion id -> name lookup for archived matches.

Riot Match-V5 documents carry ``championName`` directly, but the League client's
match-history payloads only include ``championId``.  A clip named
``Champion 51`` is useless, so the id map is resolved once and cached on disk:

* primary: the running client's game-data assets
  (``/lol-game-data/assets/v1/champion-summary.json``) -- complete, offline and
  always in sync with the installed patch
* fallback: Data Dragon (``champion.json``) when the client is closed
* last resort: ``Champion <id>`` so a capture never fails on a missing name

The cache lives at ``<cache_dir>/ddragon/champions.json`` (D: only).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional

import requests

CACHE_REL = Path("ddragon") / "champions.json"
DD_VERSIONS = "https://ddragon.leagueoflegends.com/api/versions.json"
DD_CHAMPIONS = "https://ddragon.leagueoflegends.com/cdn/{version}/data/en_US/champion.json"


def _cache_path(cfg: Any) -> Path:
    return Path(cfg.paths.cache_dir) / CACHE_REL


def load_names(cfg: Any) -> dict[int, str]:
    """Return the cached ``{championId: name}`` map (empty when never built)."""
    path = _cache_path(cfg)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out: dict[int, str] = {}
    for key, name in (raw or {}).items():
        try:
            out[int(key)] = str(name)
        except (TypeError, ValueError):
            continue
    return out


def save_names(cfg: Any, names: dict[int, str]) -> None:
    path = _cache_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {str(k): v for k, v in sorted(names.items())}
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def fetch_from_lcu(client: Any) -> dict[int, str]:
    """All champions from the running client's game-data assets."""
    data = client.get("/lol-game-data/assets/v1/champion-summary.json") or []
    names: dict[int, str] = {}
    for row in data:
        cid, name = row.get("id"), row.get("name")
        if cid is None or cid == -1 or not name:
            continue
        names[int(cid)] = str(name)
    return names


def fetch_from_ddragon(timeout: float = 20.0) -> dict[int, str]:
    version = requests.get(DD_VERSIONS, timeout=timeout).json()[0]
    data = requests.get(DD_CHAMPIONS.format(version=version), timeout=timeout).json()
    names: dict[int, str] = {}
    for row in (data.get("data") or {}).values():
        try:
            names[int(row["key"])] = str(row["name"])
        except (KeyError, TypeError, ValueError):
            continue
    return names


def ensure_names(cfg: Any, client: Any = None, refresh: bool = False, quiet: bool = True) -> dict[int, str]:
    """Load the id map, rebuilding it from the client or Data Dragon if needed."""
    names = {} if refresh else load_names(cfg)
    if names:
        return names

    if client is not None:
        try:
            names = fetch_from_lcu(client)
        except Exception as exc:  # noqa: BLE001 - a name map must never break a capture
            if not quiet:
                print(f"  champion map: client lookup failed ({type(exc).__name__}: {exc})")
            names = {}
    if not names:
        try:
            names = fetch_from_ddragon()
        except Exception as exc:  # noqa: BLE001
            if not quiet:
                print(f"  champion map: Data Dragon lookup failed ({type(exc).__name__}: {exc})")
            names = {}
    if names:
        save_names(cfg, names)
        if not quiet:
            print(f"  champion map: cached {len(names)} champions")
    return names


def champion_name(champion_id: Any, names: Optional[dict[int, str]] = None) -> Optional[str]:
    """Resolve one champion id, or None when it is unknown/absent."""
    if champion_id is None:
        return None
    try:
        cid = int(champion_id)
    except (TypeError, ValueError):
        return None
    if names:
        name = names.get(cid)
        if name:
            return name
    return None
