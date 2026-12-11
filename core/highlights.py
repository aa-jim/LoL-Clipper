"""Deterministic highlight selection from Riot Match-v5 timeline (M3+).

Picks the densest cluster of champion kills inside a game and maps the game-time
window back onto the VOD timeline. This is the "curator" seed: no ML needed, and
it centers clips on actual multi-kill fight moments instead of guessing.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .riot_client import kill_events, participant_id


@dataclass
class Highlight:
    match_id: str
    start_s: float          # VOD seconds
    end_s: float
    peak_s: float           # VOD seconds of the fight centre
    kills: int              # champion kills inside the window
    kills_total_game: int   # champion kills in the whole game
    game_time_start_s: float
    my_kills_in_window: int
    multikill: bool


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


def pick_highlight(
    match: dict,
    timeline: dict,
    puuid: str,
    vod_start_s: float,
    vod_end_s: float,
    window_s: float = 45.0,
    lead_s: float = 6.0,
    min_game_time_s: float = 120.0,
) -> Optional[Highlight]:
    """Choose the best kill-cluster window for one game, in VOD time.

    window_s is the clip length; the chosen game-time span is centred on the fight
    and then clamped so it never leaves the game's VOD interval.
    """
    pid = participant_id(match, puuid)
    my_pid = pid

    all_kills = kill_events(timeline)  # every CHAMPION_KILL, any actor
    # game-time seconds for every kill
    times = [float(ev.get("timestamp", 0)) / 1000.0 for ev in all_kills]
    times = [t for t in times if t >= 0]

    game_duration = float(match.get("info", {}).get("gameDuration", 0) or 0)
    game_len_in_vod = max(1.0, vod_end_s - vod_start_s)

    # Limit to events that fit inside the visible game window (avoid pre-game noise)
    visible = [t for t in times if min_game_time_s <= t <= game_len_in_vod]

    if visible:
        count, center, _ = _densest_window(visible, window_s - lead_s)
        if count == 0:
            center = visible[len(visible) // 2]
    else:
        # No kills seen: fall back to the middle of the game
        center = game_len_in_vod / 2.0
        count = 0

    # Build the window around the fight centre with a small lead-in for context.
    gt_start = center - window_s / 2.0
    gt_end = gt_start + window_s
    if gt_start < 0:
        gt_start = 0.0
        gt_end = window_s
    if gt_end > game_len_in_vod:
        gt_end = game_len_in_vod
        gt_start = max(0.0, gt_end - window_s)

    # kills actually inside the chosen window
    in_win = [t for t in times if gt_start <= t <= gt_end]
    my_in_win = 0
    for ev in all_kills:
        t = float(ev.get("timestamp", 0)) / 1000.0
        if gt_start <= t <= gt_end and my_pid is not None and ev.get("killerId") == my_pid:
            my_in_win += 1

    # crude multikill heuristic: two of my kills within 10s of each other
    my_times = sorted(
        float(ev.get("timestamp", 0)) / 1000.0
        for ev in all_kills
        if my_pid is not None and ev.get("killerId") == my_pid
    )
    multi = any(
        b - a <= 10.0 for a, b in zip(my_times, my_times[1:])
    )

    return Highlight(
        match_id=match.get("metadata", {}).get("matchId", "?"),
        start_s=round(vod_start_s + gt_start, 2),
        end_s=round(vod_start_s + gt_end, 2),
        peak_s=round(vod_start_s + center, 2),
        kills=len(in_win),
        kills_total_game=len(times),
        game_time_start_s=round(gt_start, 2),
        my_kills_in_window=my_in_win,
        multikill=multi,
    )
