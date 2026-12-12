"""Deterministic highlight selection from Riot Match-v5 timeline (M3+, M4.5 rewrite).

v3 changes (raw-timestamp classification):
- Riot's own `killType` / `multiKillLength` / `killStreakLength` fields are
  unreliable on some shards (observed: None / None / stuck at 0-2). Every
  notable event is now derived from the raw `timestamp` / `killerId` /
  `victimId` / `assistingParticipantIds` / `bounty` fields instead:
    * multikills: consecutive kills by one player within 10s
    * killing sprees: kills since death, tiered 3/4/5/6/7/8+
    * shutdowns: victim was on a streak >= 3 before dying
    * first blood: first champion kill of the game
- Streak tiers match the in-game announcements (Killing Spree 3, Rampage 4,
  Unstoppable 5, Dominating 6, Godlike 7, Legendary 8+).
- `find_highlights()` still returns MULTIPLE non-overlapping windows per game
  (now 1-5, default 3 via the CLI/GUI), ranked by event value, with a
  payoff-aware end so the banner/reaction is never cut off.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

from .riot_client import kill_events, participant_id

# How long LoL actually keeps these banners/announcements on screen, used to
# make sure a clip's end doesn't cut off the payoff. These are deliberately a
# little generous (real banner ~2-2.5s) to leave room for the player's/chat's
# reaction, which is often the most entertaining part of the clip.
BANNER_HOLD_S = {
    "first_blood": 3.0,
    "shutdown": 2.5,
    "kill": 1.5,
    "double": 3.0,
    "triple": 3.5,
    "quadra": 4.0,
    "penta": 5.5,
    "spree": 2.5,        # Killing Spree (streak 3)
    "rampage": 3.0,      # streak 4
    "unstoppable": 3.0,  # streak 5
    "dominating": 3.0,   # streak 6
    "godlike": 3.5,      # streak 7
    "legendary": 4.0,    # streak 8+
}

# Relative value used to rank/score clusters and whole windows. Multikills and
# high streaks dominate; plain kills are the baseline.
EVENT_VALUE = {
    "kill": 1.0,
    "first_blood": 1.5,
    "shutdown": 1.8,
    "double": 3.0,
    "triple": 5.0,
    "quadra": 8.0,
    "penta": 14.0,
    "spree": 2.0,
    "rampage": 2.8,
    "unstoppable": 4.0,
    "dominating": 5.5,
    "godlike": 7.0,
    "legendary": 9.0,
}

_MULTI_NAMES = {2: "double", 3: "triple", 4: "quadra", 5: "penta"}
MULTIKILL_WINDOW_S = 10.0


def _streak_tier(streak: int) -> Optional[str]:
    """Map a kill streak to the tier LoL announces (actual game values)."""
    if streak >= 8:
        return "legendary"
    if streak == 7:
        return "godlike"
    if streak == 6:
        return "dominating"
    if streak == 5:
        return "unstoppable"
    if streak == 4:
        return "rampage"
    if streak == 3:
        return "spree"
    return None


@dataclass
class ClassifiedKill:
    t: float                 # game-time seconds
    kind: str                # primary key into EVENT_VALUE / BANNER_HOLD_S
    label: str               # human-readable primary, e.g. "Triple Kill", "Legendary"
    value: float
    hold_s: float
    bounty: int = 0
    labels: list[str] = field(default_factory=list)  # all triggered labels (double + spree...)
    streak: int = 0
    multikill: int = 0
    raw: dict = field(default_factory=dict)


def classify_my_kills(all_kills: list[dict], my_pid: Optional[int]) -> list[ClassifiedKill]:
    """Classify every kill made by the streamer from raw kill timestamps.

    One chronological pass tracks per-player kill streaks and multikill chains
    so multikills/streak tiers/shutdowns/first blood are correct even when the
    API's own helper fields are empty.
    """
    out: list[ClassifiedKill] = []
    if my_pid is None:
        return out

    events = sorted(all_kills, key=lambda e: float(e.get("timestamp", 0) or 0))
    streak: dict[int, int] = defaultdict(int)
    multi_count: dict[int, int] = defaultdict(int)
    last_kill_t: dict[int, float] = {}
    seen_champion_kill = False

    for ev in events:
        t = float(ev.get("timestamp", 0)) / 1000.0
        killer = ev.get("killerId")
        victim = ev.get("victimId")
        bounty = int(ev.get("bounty", 0) or 0)

        # Executions (killerId 0/None) still reset the victim's streak.
        if killer in (None, 0):
            if victim:
                streak[victim] = 0
                multi_count[victim] = 0
                last_kill_t.pop(victim, None)
            seen_champion_kill = True if victim else seen_champion_kill
            continue

        prev_t = last_kill_t.get(killer)
        if prev_t is not None and (t - prev_t) <= MULTIKILL_WINDOW_S:
            multi_count[killer] += 1
        else:
            multi_count[killer] = 1
        last_kill_t[killer] = t

        victim_streak = streak.get(victim, 0) if victim else 0
        streak[killer] += 1
        killer_streak = streak[killer]
        is_first_blood = not seen_champion_kill
        seen_champion_kill = True

        if killer == my_pid:
            labels: list[str] = []
            multi = multi_count[killer]
            if multi >= 2:
                labels.append(_MULTI_NAMES.get(min(multi, 5), "penta"))
            tier = _streak_tier(killer_streak)
            if tier:
                labels.append(tier)
            if victim_streak >= 3 or bounty >= 400:
                labels.append("shutdown")
            if is_first_blood:
                labels.append("first_blood")
            if not labels:
                labels = ["kill"]

            primary = max(labels, key=lambda k: EVENT_VALUE.get(k, 1.0))
            display = _display_label(primary)

            out.append(
                ClassifiedKill(
                    t=t,
                    kind=primary,
                    label=display,
                    value=EVENT_VALUE.get(primary, 1.0),
                    hold_s=BANNER_HOLD_S.get(primary, 1.5),
                    bounty=bounty,
                    labels=[_display_label(lbl) for lbl in labels],
                    streak=killer_streak,
                    multikill=multi,
                    raw=ev,
                )
            )

        # the victim's streak/multikill chain ends on death
        if victim:
            streak[victim] = 0
            multi_count[victim] = 0
            last_kill_t.pop(victim, None)

    out.sort(key=lambda k: k.t)
    return out


def _display_label(label: str) -> str:
    if label in _MULTI_NAMES.values():
        return f"{label.capitalize()} Kill"
    if label == "first_blood":
        return "First Blood"
    if label == "shutdown":
        return "Shutdown"
    if label == "spree":
        return "Killing Spree"
    return label.capitalize()


def _label_value(label: str) -> float:
    base = label.strip().lower()
    if base == "killing spree":
        return EVENT_VALUE["spree"]
    if base == "first blood":
        return EVENT_VALUE["first_blood"]
    if base.endswith(" kill"):
        base = base[: -len(" kill")]
    return EVENT_VALUE.get(base, 1.0)


@dataclass
class Highlight:
    match_id: str
    start_s: float          # VOD seconds
    end_s: float
    peak_s: float           # VOD seconds of the fight centre
    kills: int              # champion kills (any actor) inside the window
    kills_total_game: int   # champion kills in the whole game
    game_time_start_s: float
    my_kills_in_window: int
    multikill: bool
    value: float = 0.0                 # cumulative EVENT_VALUE for ranking
    best_label: str = ""                 # highest-value event label in window, e.g. "Penta Kill"
    tags: list[str] = field(default_factory=list)  # all distinct event labels in window
    notes: list[str] = field(default_factory=list)  # e.g. "payoff truncated by VOD end"


def _densest_window(times: list[float], window_s: float) -> tuple[int, float, int]:
    """Return (count, center_time, start_index) for the densest >=window_s span."""
    if not times:
        return 0, 0.0, 0
    times = sorted(times)
    best = (0, times[0], 0)
    j = 0
    for i in range(len(times)):
        while j < len(times) and times[j] - times[i] <= window_s:
            j += 1
        count = j - i
        if count > best[0]:
            center = (times[i] + times[j - 1]) / 2.0
            best = (count, center, i)
    return best


def _cluster_my_kills(my_kills: list[ClassifiedKill], merge_gap_s: float = 12.0) -> list[list[ClassifiedKill]]:
    """Group the streamer's classified kills into clusters (candidate fights).

    Kills within merge_gap_s of each other join the same cluster -- this is
    what keeps a 4-kill spree as ONE clip instead of four overlapping ones.
    """
    if not my_kills:
        return []
    clusters: list[list[ClassifiedKill]] = [[my_kills[0]]]
    for k in my_kills[1:]:
        if k.t - clusters[-1][-1].t <= merge_gap_s:
            clusters[-1].append(k)
        else:
            clusters.append([k])
    return clusters


def _build_window_for_cluster(
    cluster: list[ClassifiedKill],
    all_kill_times: list[float],
    game_len_in_vod: float,
    window_s: float,
    min_clip_s: float,
    max_clip_s: float,
    lead_s: float,
    tail_pad_s: float,
) -> tuple[float, float, float, list[str]]:
    """Return (gt_start, gt_end, peak, notes) in game-time seconds for one cluster.

    Base window is centred on the cluster like before (lead_s worth of extra
    lead-in), but the END is then pushed out so the highest-value event's
    on-screen banner + a reaction tail is never cut off, clamped to
    max_clip_s total and to the visible game length. Emits `notes` when a
    clamp had to sacrifice payoff tail or lead-in coverage, so callers/GUI
    can flag the clip for human review instead of silently shipping a cut
    highlight.
    """
    notes: list[str] = []
    first_t = cluster[0].t
    last_t = cluster[-1].t
    span = max(last_t - first_t, 0.0)
    center = (first_t + last_t) / 2.0

    base = max(window_s, min_clip_s, span + lead_s + tail_pad_s)
    gt_start = center - base / 2.0
    gt_end = gt_start + base

    # Make sure the payoff of the LAST (often the biggest) event in the
    # cluster is fully visible: end must be >= last_t + its hold + tail pad.
    best = max(cluster, key=lambda k: k.value)
    last_hold = cluster[-1].hold_s
    required_end = max(last_t + last_hold + tail_pad_s,
                        last_t + best.hold_s + tail_pad_s)
    if gt_end < required_end:
        gt_end = required_end
        gt_start = gt_end - base

    if gt_start < 0:
        gt_start = 0.0
        gt_end = gt_start + base

    if gt_end - gt_start > max_clip_s:
        # keep the tail (payoff) fixed, trim the lead-in first
        overflow = (gt_end - gt_start) - max_clip_s
        gt_start += overflow
        if gt_start > first_t:
            notes.append("max_clip_s trimmed lead-in past the cluster's first kill")

    if gt_end > game_len_in_vod:
        gt_end = game_len_in_vod
        gt_start = max(0.0, gt_end - min(max_clip_s, base))
        if gt_end < required_end - 0.05:
            notes.append("payoff truncated by VOD/game end")

    return round(gt_start, 2), round(gt_end, 2), round(center, 2), notes


def find_highlights(
    match: dict,
    timeline: dict,
    puuid: str,
    vod_start_s: float,
    vod_end_s: float,
    window_s: float = 45.0,
    lead_s: float = 6.0,
    tail_pad_s: float = 2.5,
    min_game_time_s: float = 0.0,
    min_clip_s: float = 25.0,
    max_clip_s: float = 65.0,
    merge_gap_s: float = 12.0,
    max_per_game: int = 3,
    min_value: float = 1.0,
) -> list[Highlight]:
    """Return up to `max_per_game` ranked, non-overlapping Highlights for one game.

    Replaces the old "exactly one densest cluster" behaviour. Every streamer
    kill is classified from raw kill timestamps (multikill/streak/shutdown/
    first blood/plain), kills are grouped into clusters, each cluster becomes a
    candidate window with a payoff-aware end time, and candidates are ranked by
    cumulative value and returned non-overlapping (highest value wins when two
    clusters would produce overlapping VOD windows).
    """
    my_pid = participant_id(match, puuid)
    all_kills = kill_events(timeline)
    all_kill_times = sorted(
        t for t in (float(ev.get("timestamp", 0)) / 1000.0 for ev in all_kills) if t >= 0
    )
    game_duration = float(match.get("info", {}).get("gameDuration", 0) or 0)
    game_len_in_vod = max(1.0, vod_end_s - vod_start_s)

    my_kills_all = classify_my_kills(all_kills, my_pid)
    # ignore pre-game/very-early noise the same way the old code did
    my_kills = [k for k in my_kills_all if k.t >= min_game_time_s]

    candidates: list[Highlight] = []

    if my_kills:
        clusters = _cluster_my_kills(my_kills, merge_gap_s=merge_gap_s)
        for cluster in clusters:
            gt_start, gt_end, center, notes = _build_window_for_cluster(
                cluster, all_kill_times, game_len_in_vod, window_s,
                min_clip_s, max_clip_s, lead_s, tail_pad_s,
            )
            in_win_all = [t for t in all_kill_times if gt_start <= t <= gt_end]
            my_in_win = [k for k in my_kills_all if gt_start <= k.t <= gt_end]
            # Value = best event + a small bonus for each extra banner the same
            # kill/window triggered (e.g. a double kill that is also a spree).
            value = sum(
                k.value + 0.5 * max(0, len(k.labels) - 1) for k in my_in_win
            )
            if value < min_value:
                continue
            best = max(my_in_win, key=lambda k: k.value) if my_in_win else None
            tags: list[str] = []
            for k in my_in_win:
                for lbl in (k.labels or [k.label]):
                    if lbl not in tags:
                        tags.append(lbl)
            tags.sort(key=lambda lbl: -_label_value(lbl))
            multikill = any(k.multikill >= 2 for k in my_in_win)
            candidates.append(
                Highlight(
                    match_id=match.get("metadata", {}).get("matchId", "?"),
                    start_s=round(vod_start_s + gt_start, 2),
                    end_s=round(vod_start_s + gt_end, 2),
                    peak_s=round(vod_start_s + center, 2),
                    kills=len(in_win_all),
                    kills_total_game=len(all_kill_times),
                    game_time_start_s=round(gt_start, 2),
                    my_kills_in_window=len(my_in_win),
                    multikill=multikill,
                    value=round(value, 2),
                    best_label=(best.label if best else ""),
                    tags=tags,
                    notes=notes,
                )
            )
    else:
        # No streamer kills at all: fall back to the single densest
        # all-kill cluster (old behaviour) so a game still yields *something*
        # reviewable, just with low value so it ranks last overall.
        visible = [t for t in all_kill_times if min_game_time_s <= t <= game_len_in_vod]
        if visible:
            count, center, _ = _densest_window(visible, window_s - lead_s)
        else:
            center, count = game_len_in_vod / 2.0, 0
        gt_start = max(0.0, center - window_s / 2.0)
        gt_end = min(game_len_in_vod, gt_start + window_s)
        in_win = [t for t in all_kill_times if gt_start <= t <= gt_end]
        candidates.append(
            Highlight(
                match_id=match.get("metadata", {}).get("matchId", "?"),
                start_s=round(vod_start_s + gt_start, 2),
                end_s=round(vod_start_s + gt_end, 2),
                peak_s=round(vod_start_s + center, 2),
                kills=len(in_win),
                kills_total_game=len(all_kill_times),
                game_time_start_s=round(gt_start, 2),
                my_kills_in_window=0,
                multikill=False,
                value=max(0.1, len(in_win) * 0.3),
                best_label="",
                tags=[],
            )
        )

    # Rank by value, then drop overlapping lower-value windows (in VOD time).
    candidates.sort(key=lambda h: h.value, reverse=True)
    selected: list[Highlight] = []
    for cand in candidates:
        overlaps = any(
            not (cand.end_s <= sel.start_s or cand.start_s >= sel.end_s)
            for sel in selected
        )
        if overlaps:
            continue
        selected.append(cand)
        if len(selected) >= max_per_game:
            break

    selected.sort(key=lambda h: h.start_s)
    return selected


def pick_highlight(
    match: dict,
    timeline: dict,
    puuid: str,
    vod_start_s: float,
    vod_end_s: float,
    window_s: float = 45.0,
    lead_s: float = 6.0,
    min_game_time_s: float = 0.0,
) -> Optional[Highlight]:
    """Backward-compatible wrapper: best single Highlight for one game.

    Existing scripts (make_short.py, cli.py, gui.py) call this expecting one
    result; new code should prefer `find_highlights()` to get the full
    ranked, multi-clip list (including spree/multikill moments).
    """
    highlights = find_highlights(
        match, timeline, puuid, vod_start_s, vod_end_s,
        window_s=window_s, lead_s=lead_s, min_game_time_s=min_game_time_s,
        max_per_game=1,
    )
    return highlights[0] if highlights else None