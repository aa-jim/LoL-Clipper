"""Archive League matches permanently so old VODs can still be clipped.

Why
---
Two retention rules can lose a game before its VOD exists:

* Riot Match-V5 normally keeps everything, but some shards have gaps
  (``SG2_188469632`` 404s on every routing).
* The client only keeps ~20 recent matches locally and those roll off.

So every match we can see -- from Riot *or* the running client -- is snapshotted
into ``<cache_dir>/riot/archive`` (see ``core.riot_archive``).  Running this in
``--watch`` mode means the archive is complete minutes after a game ends, hours
before the VOD is even downloadable.

What the watcher records
------------------------
* matches + timelines as soon as the client lists them (survives Riot gaps)
* the exact in-game 0:00 wall clock, sampled from the Live Client Data API while
  you are in a game (the client never stores it, Riot sometimes has no data)
* a later upgrade from Match-V5 when Riot's index catches up

2026-12-14 hardening
---------------------
Two bugs were found from a real archive with several ``start=None`` entries
that had full KDA (meaning the post-game client capture worked fine, but the
*live* 0:00 sample never landed):

1. ``capture_live_start`` only tried the Live Client Data API (port 2999) for
   a fixed 5 attempts / ~15s total, once per watch-loop iteration. If the
   loading screen took longer than that to bring port 2999 up -- common on a
   slow PC or a laggy champ-select -> loading transition -- that poll cycle
   was wasted and the watcher then slept a full ``--interval`` (120s default)
   before trying again. For a short game, a couple of unlucky misses in a row
   means 0:00 is never captured.
   Fix: ``capture_live_start`` now retries for a time BUDGET (default 90s)
   instead of a fixed attempt count, and is idempotent (checks
   ``get_live_start`` first) so calling it again costs nothing.

2. The watch loop slept the full ``--interval`` after every InProgress poll
   regardless of whether a sample was captured.
   Fix: while InProgress and no sample has landed yet, the loop now re-polls
   every ~10s (fast path) instead of waiting the full interval, and only
   falls back to the normal interval once a sample is confirmed captured.

3. A few of the oldest archive entries have ``champion=None`` AND ``dur=0``
   (not just ``start=None``) -- that is a different failure: the client's
   match-history *detail* endpoint was queried too early / returned an
   incomplete payload (no ``participants``), and that incomplete shell got
   archived permanently.
   Fix: ``_capture_from_lcu`` now retries the detail fetch (a couple of times
   with a short delay) if ``participants`` comes back empty before giving up
   and archiving what it has.

4. THE actual root cause for "start=None" (found 2026-12-14, Day 6): none of
   the above ever ran. ``LcuClient.gameflow_session()`` called
   ``/lol-gameflow/v1/gameflow-session``, which 404s on the live client, so
   ``current_game_id()`` raised before port 2999 was ever polled. The log had
   135 such errors and ``live_starts.json`` was ``{}`` -- not a single live
   sample had ever been captured; matches that did have a start came from
   Riot. Fix: use ``/lol-gameflow/v1/session`` (old path kept as fallback),
   tolerate a missing game id, store samples in ``live_samples.json`` by wall
   clock, and never let the 404 escape into the watch loop.

Usage
-----
    # always-on watcher (this is what the logon task runs)
    python scripts/archive_matches.py --watch --interval 120

    # one pass over the last 30 days (client open)
    python scripts/archive_matches.py --days 30

    # specific client game id(s) / no client
    python scripts/archive_matches.py --match-id 188469632
    python scripts/archive_matches.py --no-lcu

    # inspect what is archived
    python scripts/archive_matches.py --list
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.champions import ensure_names
from core.config_loader import as_mapping, load_config
from core.lcu import (
    LcuClient,
    LcuError,
    LcuNotFound,
    LiveClient,
    normalize_game,
    normalize_timeline,
)
from core.riot_archive import (
    append_live_sample,
    archive_root,
    get_live_start,
    has_timeline,
    import_cache,
    is_complete,
    list_entries,
    load_index,
    needs_upgrade,
    save_match,
    save_timeline,
    set_live_start,
    touch_entry,
)
from core.riot_client import RiotClient, RiotError

IN_PROGRESS_PHASES = {"InProgress", "Reconnect", "GameStart"}
POST_GAME_PHASES = {"PreEndOfGame", "EndOfGame", "WaitingForStats"}

# How long capture_live_start() will keep retrying the Live Client Data API
# (port 2999) in ONE call before giving up and returning to the watch loop.
# The watch loop itself fast-polls (see FAST_POLL_S) while InProgress and no
# sample has landed yet, so the effective total retry window across several
# watch-loop iterations is much longer than this single-call budget.
LIVE_START_BUDGET_S = 90.0

# Watch-loop poll interval while a game is InProgress and no live-start
# sample has been captured for it yet. Deliberately short: port 2999 can take
# anywhere from a few seconds to over a minute to come up after the client
# reports InProgress, and missing that window used to cost a full
# --interval (120s default) before the next try.
FAST_POLL_S = 10.0

# Retry budget for a client match-history "detail" fetch that came back
# without participants (queried too early / client still writing history).
DETAIL_RETRY_ATTEMPTS = 3
DETAIL_RETRY_DELAY_S = 5.0


# --- logging ----------------------------------------------------------------
class Log:
    def __init__(self, path: Optional[Path], quiet: bool = False) -> None:
        self.path = path
        self.quiet = quiet
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)

    def __call__(self, message: str = "") -> None:
        if not self.quiet:
            print(message, flush=True)
        if self.path:
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            try:
                with open(self.path, "a", encoding="utf-8") as fh:
                    fh.write(f"{stamp} {message}\n")
            except OSError:
                pass


# --- clients ----------------------------------------------------------------
def _riot(cfg) -> Optional[RiotClient]:
    key = os.environ.get(cfg.riot.api_key_env, "").strip()
    if not key:
        return None
    return RiotClient(
        key,
        cfg.riot.platform,
        cfg.riot.routing,
        account_routing=getattr(cfg.riot, "account_routing", None),
        cache_dir=Path(cfg.paths.cache_dir) / "riot",
        archive_dir=archive_root(cfg),
        account_puuid=getattr(cfg.riot, "streamer_puuid", None),
    )


def _game_start(game: dict) -> Optional[float]:
    start = game.get("gameStartTimestamp")
    if start:
        return start / 1000.0
    creation = game.get("gameCreation")
    return creation / 1000.0 if creation else None


def _recent_lcu_games(lcu: LcuClient, days: int, count: int) -> list[dict]:
    games = lcu.recent_games(0, count)
    cutoff = datetime.now(timezone.utc) - timedelta(days=max(days, 0))
    kept: list[dict] = []
    for game in games:
        start = _game_start(game)
        if start is None:
            continue
        if datetime.fromtimestamp(start, tz=timezone.utc) >= cutoff:
            kept.append(game)
    return kept


def _match_id_for(game: dict, platform: str) -> str:
    platform_id = str(game.get("platformId") or platform).upper()
    return f"{platform_id}_{game.get('gameId')}"


def _normalise_match_id(value: str | int, platform: str) -> str:
    """Accept ``188469632`` or ``SG2_188469632`` and return the archived form."""
    text = str(value).strip()
    if "_" in text:
        return text.upper()
    return f"{str(platform).upper()}_{text}"


def _override_start_ms(cfg, match_id: str) -> Optional[int]:
    """Exact start from ``riot.match_start_overrides`` (ISO), if configured."""
    overrides = as_mapping(getattr(cfg.riot, "match_start_overrides", None))
    raw = overrides.get(match_id) or overrides.get(match_id.split("_", 1)[-1])
    if not raw:
        return None
    try:
        return int(
            datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp() * 1000
        )
    except (TypeError, ValueError):
        return None


# --- capture ----------------------------------------------------------------
def _stamp_account(doc: dict, cfg, account_puuid: Optional[str]) -> dict:
    """Give our participant the canonical Riot puuid.

    The client reports puuids as UUIDs while Match-V5 (and therefore the config,
    alignment and highlight code) uses Riot's encrypted puuid.  Without this,
    ``participant(match, cfg.riot.streamer_puuid)`` finds nothing and every clip
    is named ``None``.
    """
    riot_id = getattr(cfg.riot, "streamer_riot_id", None) or ""
    if not account_puuid or "#" not in riot_id:
        return doc
    name, tag = riot_id.split("#", 1)
    name_cf, tag_cf = name.strip().casefold(), tag.strip().casefold()
    renames: dict[str, str] = {}
    for p in doc.get("info", {}).get("participants", []) or []:
        game_name = (p.get("riotIdGameName") or p.get("summonerName") or "").strip().casefold()
        game_tag = (p.get("riotIdTagline") or "").strip().casefold()
        if game_name == name_cf and (not game_tag or game_tag == tag_cf):
            if p.get("puuid") and p["puuid"] != account_puuid:
                renames[p["puuid"]] = account_puuid
                p["lcuPuuid"] = p["puuid"]
            p["puuid"] = account_puuid
    meta = doc.setdefault("metadata", {})
    if renames and meta.get("participants"):
        meta["participants"] = [renames.get(p, p) for p in meta["participants"]]
    return doc


def _capture_from_riot(
    riot: RiotClient, match_id: str, account_puuid: Optional[str], log: Log, force: bool
) -> Optional[str]:
    """Fetch + archive from Match-V5. Returns 'riot', 'riot-cached' or None."""
    if not force:
        idx = load_index(riot.archive_dir)
        entry = idx["matches"].get(match_id) or {}
        if entry.get("source") == "riot" and entry.get("game_start_utc"):
            return "riot"  # already authoritative
    try:
        match = riot.fetch_match(match_id, use_cache=not force)
    except RiotError as exc:
        log(f"    riot: {str(exc).split(':')[0]}")
        return None
    if not match.get("info", {}).get("gameStartTimestamp"):
        # Riot returned something unusable; keep the client copy.
        return None
    try:
        timeline = riot.timeline(match_id)
    except RiotError as exc:
        log(f"    riot timeline: {str(exc).split(':')[0]}")
        return None
    save_match(riot.archive_dir, match, source="riot", account_puuid=account_puuid)
    save_timeline(riot.archive_dir, match_id, timeline, source="riot")
    return "riot"


def _fetch_game_detail(lcu: LcuClient, game_id, log: Log) -> dict:
    """Fetch one game's match-history detail, retrying if it comes back empty.

    The client sometimes answers the detail endpoint with a payload that has
    no ``participants`` yet (queried a moment too early, right as the game
    finishes writing its own history). Archiving that shell permanently is
    what produced entries like ``champion=None dur=0`` in the index. Retry a
    few times with a short delay before giving up and returning whatever was
    last fetched (so callers can still archive something rather than crash).
    """
    detail: dict = {}
    for attempt in range(1, DETAIL_RETRY_ATTEMPTS + 1):
        try:
            detail = lcu.game(game_id) or {}
        except LcuNotFound as exc:
            log(f"    lcu detail unavailable ({exc})")
            return detail
        except LcuError as exc:
            log(f"    lcu detail error ({exc})")
            return detail
        if detail.get("participants"):
            return detail
        if attempt < DETAIL_RETRY_ATTEMPTS:
            log(f"    lcu detail for {game_id} has no participants yet "
                f"(attempt {attempt}/{DETAIL_RETRY_ATTEMPTS}), retrying in "
                f"{DETAIL_RETRY_DELAY_S:.0f}s ...")
            time.sleep(DETAIL_RETRY_DELAY_S)
    log(f"    WARN: lcu detail for {game_id} still has no participants after "
        f"{DETAIL_RETRY_ATTEMPTS} attempts; archiving what we have")
    return detail


def _capture_from_lcu(
    lcu: LcuClient,
    root: Path,
    game: dict,
    cfg,
    account_puuid: Optional[str],
    log: Log,
) -> Optional[str]:
    game_id = game.get("gameId")
    match_id = _match_id_for(game, cfg.riot.platform)
    detail = game
    # The list entry is usually complete; fetch the detail endpoint when the
    # list payload is missing the fields alignment needs. Retries internally
    # if the detail endpoint itself comes back without participants.
    if not detail.get("participants"):
        detail = _fetch_game_detail(lcu, game_id, log) or detail

    names = ensure_names(cfg, client=lcu)
    normalized = normalize_game(
        detail,
        cfg.riot.platform,
        champion_names=names,
        game_start_ms=_override_start_ms(cfg, match_id),
    )
    normalized = _stamp_account(normalized, cfg, account_puuid)
    if normalized.get("info", {}).get("gameStartTimestamp") and not normalized["info"].get("gameStartSource"):
        normalized["info"]["gameStartSource"] = "override"
    save_match(root, normalized, source="lcu", account_puuid=account_puuid)

    try:
        timeline_raw = lcu.timeline(game_id)
    except (LcuNotFound, LcuError) as exc:
        log(f"    lcu timeline unavailable ({exc}) -- match archived without timeline")
        return "lcu-no-timeline"
    save_timeline(root, match_id, normalize_timeline(timeline_raw), source="lcu")
    return "lcu"


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _acquire_watch_lock(lock_path: Path) -> bool:
    """Return False when another watcher is already running.

    Uses an exclusive create so two watchers launched at the same instant (e.g.
    the Startup shortcut plus a manual double-click) cannot both win.
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)

    def _alive(pid: int) -> bool:
        return bool(pid and pid != os.getpid() and _pid_alive(pid))

    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            pid = int(lock_path.read_text(encoding="utf-8").strip() or 0)
        except (OSError, ValueError):
            pid = 0
        if _alive(pid):
            return False
        # stale lock from a previous run
        try:
            lock_path.unlink()
        except OSError:
            return False
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return False
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(str(os.getpid()))
    return True


def capture_live_start(
    cfg, lcu: LcuClient, log: Log, max_wait_s: float = LIVE_START_BUDGET_S
) -> Optional[float]:
    """Record the exact in-game 0:00 wall clock while a game is running.

    Retries the Live Client Data API (port 2999) for up to ``max_wait_s``
    seconds -- NOT a fixed attempt count -- because port 2999 can take well
    over the old 15s budget to come up after the client reports InProgress,
    especially on a slow loading screen.

    A game id is optional: the LCU session endpoint is not reliable in every
    client patch, and the sample is stored in ``live_samples.json`` by wall
    clock regardless, then paired with the match via ``gameCreation`` when the
    post-game capture lands.

    Returns the captured 0:00 epoch (existing samples count too), or None when
    nothing could be read within the budget -- callers should retry soon rather
    than treat None as permanent.
    """
    game_id: Optional[int] = None
    try:
        game_id = lcu.current_game_id()
    except (LcuError, LcuNotFound) as exc:
        log(f"[live-start] no game id yet ({exc}); sampling by wall clock")
    else:
        if game_id:
            existing = get_live_start(cfg, game_id)
            if existing is not None:
                return existing
    if game_id:
        log(f"[live-start] game_id={game_id}")

    deadline = time.time() + max_wait_s
    attempt = 0
    while time.time() < deadline:
        attempt += 1
        game_time: Optional[float] = None
        try:
            with LiveClient() as live:
                game_time = live.game_time()
        except LcuError as exc:
            log(f"[live-start] attempt {attempt}: LiveClient not reachable ({exc})")
            time.sleep(3)
            continue
        if game_time is None:
            if attempt == 1 or attempt % 5 == 0:
                log(f"[live-start] attempt {attempt}: game_time not available yet")
            time.sleep(3)
            continue

        start = time.time() - game_time
        stored, is_new = append_live_sample(cfg, start, game_id, game_time)
        if game_id:
            set_live_start(cfg, game_id, stored)
        if is_new:
            log(
                f"  live start {game_id or '(unknown id)'}: 0:00 at "
                f"{datetime.fromtimestamp(stored, tz=timezone.utc).isoformat()} "
                f"(gameTime {game_time:.0f}s, attempt {attempt})"
            )
        return stored

    log(f"[live-start] could not read LiveClient game_time for game {game_id} "
        f"after {attempt} attempt(s)/{max_wait_s:.0f}s -- will retry on next poll")
    return None


# --- one pass ---------------------------------------------------------------
def run_once(
    cfg,
    args,
    riot: Optional[RiotClient],
    log: Log,
    lcu: Optional[LcuClient] = None,
    open_client: bool = True,
) -> dict:
    root = archive_root(cfg)
    summary = {"captured": 0, "skipped": 0, "upgraded": 0, "failed": 0}

    own_client = False
    if lcu is None and not args.no_lcu and open_client:
        try:
            lcu = LcuClient(args.lockfile)
            own_client = True
            log(f"client: {lcu.base}")
        except LcuError as exc:
            log(f"client: unavailable ({exc})")

    account_puuid = args.puuid or getattr(cfg.riot, "streamer_puuid", None)

    targets: list[tuple[str, Optional[dict]]] = []
    if args.match_id:
        targets = [(_normalise_match_id(mid, cfg.riot.platform), None) for mid in args.match_id]
    elif lcu:
        games = _recent_lcu_games(lcu, args.days, args.count)
        log(f"client history: {len(games)} game(s) in the last {args.days} day(s)")
        targets = [(_match_id_for(g, cfg.riot.platform), g) for g in games]
    elif riot:
        puu = account_puuid
        if not puu:
            puu = riot.account_by_riot_id(cfg.riot.streamer_riot_id)["puuid"]
        ids = riot.match_ids(puu, count=args.count)
        log(f"riot history: {len(ids)} match(es)")
        targets = [(mid, None) for mid in ids]
    else:
        log("Nothing to do: client closed, no match ids, and no Riot API key.")
        return summary

    index = load_index(root)["matches"]
    for match_id, game in sorted(targets, key=lambda t: t[0]):
        entry = index.get(match_id) or {}
        if not args.force and is_complete(root, match_id) and not needs_upgrade(entry):
            summary["skipped"] += 1
            continue

        if is_complete(root, match_id) and needs_upgrade(entry) and not args.force:
            # Client capture whose start is still unknown; Riot may now have it.
            last_try = entry.get("last_upgrade_at")
            recent = False
            if last_try:
                try:
                    recent = (
                        datetime.now(timezone.utc) - datetime.fromisoformat(last_try)
                    ).total_seconds() < 6 * 3600
                except (TypeError, ValueError):
                    recent = False
            if riot is not None and not recent:
                source = _capture_from_riot(riot, match_id, account_puuid, log, force=True)
                touch_entry(
                    root,
                    match_id,
                    last_upgrade_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    upgrade_attempts=int(entry.get("upgrade_attempts", 0)) + 1,
                )
                if source == "riot":
                    summary["upgraded"] += 1
                    log(f"  {match_id}: upgraded from Match-V5")
                    continue
            summary["skipped"] += 1
            continue

        log(f"  {match_id}: capturing ...")
        source = (
            _capture_from_riot(riot, match_id, account_puuid, log, args.force)
            if riot is not None
            else None
        )
        if source is None and lcu is not None:
            try:
                detail = game
                if detail is None:
                    detail = lcu.game(match_id.split("_", 1)[-1])
                source = _capture_from_lcu(lcu, root, detail, cfg, account_puuid, log)
            except (LcuError, LcuNotFound, KeyError) as exc:
                log(f"    lcu capture failed: {exc}")
        if source is None:
            summary["failed"] += 1
            log("    FAILED (no source had this match)")
            continue
        summary["captured"] += 1
        note = "" if has_timeline(root, match_id) else "  (no timeline -- highlights may need review)"
        log(f"    captured via {source}{note}")
        index = load_index(root)["matches"]

    if own_client and lcu:
        lcu.close()
    return summary


def apply_overrides(cfg, log: Log) -> dict:
    """Stamp configured start overrides into already-archived client matches."""
    from core.riot_archive import load_match, save_match

    root = archive_root(cfg)
    overrides = as_mapping(getattr(cfg.riot, "match_start_overrides", None))
    summary = {"applied": 0, "missing": 0}
    for raw_mid, value in overrides.items():
        match_id = _normalise_match_id(raw_mid, cfg.riot.platform)
        doc = load_match(root, match_id)
        if not doc:
            summary["missing"] += 1
            continue
        start_ms = _override_start_ms(cfg, match_id)
        if not start_ms:
            log(f"  {match_id}: override {value!r} could not be parsed")
            continue
        changed = doc.get("info", {}).get("gameStartTimestamp") != start_ms
        doc.setdefault("info", {})["gameStartTimestamp"] = start_ms
        doc["info"]["gameStartSource"] = "override"
        save_match(
            root,
            doc,
            source=doc["info"].get("source", "lcu"),
            account_puuid=getattr(cfg.riot, "streamer_puuid", None),
        )
        if changed:
            summary["applied"] += 1
            log(f"  {match_id}: start set from override ({value})")
    return summary


def reindex(cfg, log: Log) -> int:
    """Rebuild index.json from the archived match documents."""
    from core.riot_archive import load_match, match_path

    root = archive_root(cfg)
    count = 0
    for path in sorted((root / "matches").glob("*.json")):
        doc = load_match(root, path.stem)
        if not doc:
            continue
        source = (doc.get("info") or {}).get("source") or "riot"
        save_match(
            root,
            doc,
            source=source,
            account_puuid=getattr(cfg.riot, "streamer_puuid", None),
        )
        count += 1
    log(f"reindexed {count} match(es)")
    return count


def print_index(cfg) -> None:
    root = archive_root(cfg)
    entries = list_entries(root)
    print(f"archive: {root}")
    print(f"{len(entries)} game(s)")
    for e in entries:
        print(
            f"  {str(e.get('match_id')):<18} {str(e.get('champion')):<12} "
            f"{e.get('kills')}/{e.get('deaths')}/{e.get('assists')}  "
            f"start={e.get('game_start_utc')}  dur={e.get('duration_s')}  "
            f"src={e.get('source')}  timeline={e.get('has_timeline')}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Archive League matches for later VOD clipping")
    parser.add_argument("--days", type=int, default=30, help="How far back to capture (default 30)")
    parser.add_argument("--count", type=int, default=40, help="How many recent games to inspect (default 40)")
    parser.add_argument("--match-id", action="append", default=[], help="Specific game id(s) to capture (repeatable)")
    parser.add_argument("--puuid", default=None, help="Override the account puuid")
    parser.add_argument("--lockfile", default=None, help="Path to the client lockfile (auto-detected by default)")
    parser.add_argument("--no-lcu", action="store_true", help="Do not talk to the client; use Match-V5 only")
    parser.add_argument("--watch", action="store_true", help="Keep running and capture new games as they appear")
    parser.add_argument("--interval", type=int, default=120, help="Watch poll interval in seconds (default 120)")
    parser.add_argument("--force", action="store_true", help="Re-capture matches already in the archive")
    parser.add_argument("--list", action="store_true", help="Print the archive index and exit")
    parser.add_argument("--apply-overrides", action="store_true",
                        help="Stamp riot.match_start_overrides into archived matches and exit")
    parser.add_argument("--reindex", action="store_true",
                        help="Rebuild index.json from the archived match files and exit")
    parser.add_argument("--no-import", action="store_true", help="Skip migrating the volatile .cache/riot files")
    parser.add_argument("--log", default=None, help="Append to this log file (default: <cache>/logs/archive.log when watching)")
    parser.add_argument("--quiet", action="store_true", help="Only write to the log file")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    cfg = load_config()
    log_path = Path(args.log) if args.log else None
    if log_path is None and args.watch:
        log_path = Path(cfg.paths.cache_dir) / "logs" / "archive.log"
    log = Log(log_path, quiet=args.quiet)

    if args.list:
        print_index(cfg)
        return 0

    if args.reindex:
        reindex(cfg, log)
        return 0

    if args.apply_overrides:
        summary = apply_overrides(cfg, log)
        log(f"overrides applied: {summary['applied']} (missing {summary['missing']})")
        return 0

    if not args.no_import:
        migrated = import_cache(cfg)
        if migrated["matches"] or migrated["timelines"]:
            log(
                f"migrated .cache/riot -> archive: {migrated['matches']} match(es), "
                f"{migrated['timelines']} timeline(s)"
            )

    riot = _riot(cfg)
    if riot is None:
        log("riot: no API key (RIOT_API_KEY) -- client-only mode")

    if not args.watch:
        summary = run_once(cfg, args, riot, log)
        log(
            f"ARCHIVE DONE: captured={summary['captured']} upgraded={summary['upgraded']} "
            f"skipped={summary['skipped']} failed={summary['failed']}"
        )
        log(f"root: {archive_root(cfg)}")
        return 0 if summary["failed"] == 0 else 1

    log(f"watching every {args.interval}s -- Ctrl+C to stop (log: {log_path})")
    lock_path = Path(cfg.paths.cache_dir) / "logs" / "archive_watch.pid"
    if not _acquire_watch_lock(lock_path):
        log("another watcher is already running -- exiting")
        return 0
    try:
        polls = 0
        while True:
            polls += 1
            client: Optional[LcuClient] = None
            try:
                try:
                    client = LcuClient(args.lockfile)
                except LcuError:
                    client = None

                if client is not None:
                    phase = ""
                    try:
                        phase = client.gameflow_phase()
                    except (LcuError, LcuNotFound):
                        phase = ""
                    if phase in IN_PROGRESS_PHASES:
                        try:
                            got_start = capture_live_start(cfg, client, log)
                        except Exception as exc:  # noqa: BLE001 - keep sampling
                            log(f"[live-start] error: {type(exc).__name__}: {exc}")
                            got_start = None
                        # Fast-poll while we still don't have a 0:00 sample:
                        # the old code waited a full --interval (120s) after
                        # every attempt, which is how a short/unlucky game
                        # could end before a second try ever happened.
                        if got_start is not None:
                            time.sleep(max(30, args.interval))
                        else:
                            time.sleep(FAST_POLL_S)
                        continue
                    # log the non-game phase occasionally so we can see why
                    # live-start capture isn't firing during a game
                    if polls % 15 == 1:
                        log(f"[watch] client connected, phase={phase!r} (not in-game)")
                    sweep = run_once(cfg, args, riot, log, lcu=client, open_client=False)
                    if sweep["captured"] or sweep["failed"] or sweep["upgraded"]:
                        log(
                            f"  sweep: captured={sweep['captured']} "
                            f"upgraded={sweep['upgraded']} failed={sweep['failed']}"
                        )
                elif args.match_id or polls % 15 == 1:
                    # Client closed: nothing new can appear, so only sweep Riot
                    # occasionally (keeps API usage near zero while idle).
                    sweep = run_once(cfg, args, riot, log, open_client=False)
                    if sweep["captured"] or sweep["failed"] or sweep["upgraded"]:
                        log(
                            f"  sweep: captured={sweep['captured']} "
                            f"upgraded={sweep['upgraded']} failed={sweep['failed']}"
                        )
            except Exception as exc:  # noqa: BLE001 - the watcher must survive
                log(f"watch error: {type(exc).__name__}: {exc}")
            finally:
                if client is not None:
                    client.close()
            time.sleep(max(30, args.interval))
    except KeyboardInterrupt:
        log("stopped")
        return 0
    finally:
        try:
            lock_path.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    raise SystemExit(main())