"""Candidate scoring / curation (M4).

Deterministic scorer that ranks highlight windows using signals we already have:
- kill density inside the window (Riot timeline)
- streamer participation (my kills)
- multikill heuristic
- audio hype (peak RMS) when available

Emits a reviewable, ranked JSON. Optional model-based scoring can layer on top
(config.ai.model / Ollama local) via `ai_score=True`; falls back to deterministic
when unavailable.
"""
from __future__ import annotations

import json
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

from .config_loader import Config
from .highlights import pick_highlight
from .ingest import audio_rms
from .ffmpeg_utils import extract_audio_wav
from .riot_client import RiotClient, participant


@dataclass
class ScoredClip:
    match_id: str
    champion: Optional[str]
    queue_id: Optional[int]
    start_s: float
    end_s: float
    peak_s: float
    duration_s: float
    kills_in_window: int
    kills_total_game: int
    my_kills_in_window: int
    multikill: bool
    audio_peak_rms: Optional[float]
    score: float
    reasons: list[str]


def _clip_audio_peak(cfg: Config, vod_path: str | Path, start_s: float, end_s: float) -> Optional[float]:
    """Peak 1s RMS inside [start_s,end_s] using the cached/full wav when present."""
    work = Path(cfg.paths.work_dir)
    wav = work / "audio.wav"
    if not wav.exists():
        # extract once; cheap relative to render
        extract_audio_wav(cfg.ffmpeg_path(), vod_path, wav, int(cfg.ffmpeg.audio_rate))
    times, rms = audio_rms(wav, 1.0)
    if len(rms) == 0:
        return None
    mask = (times >= start_s) & (times <= end_s)
    vals = rms[mask]
    if len(vals) == 0:
        return None
    return float(vals.max())


def try_model_score(cfg: Config, clip: ScoredClip) -> Optional[float]:
    """Optional LLM score (0-10). Tries local Ollama; returns None on any failure."""
    model = getattr(getattr(cfg, "ai", None), "model", None) or "llama3.2"
    # Only attempt local Ollama-style endpoint; no cloud secrets assumed.
    prompt = (
        "Rate this League of Legends highlight clip for YouTube Shorts virality from 0-10. "
        "Return ONLY a number.\n"
        f"champion={clip.champion} kills_in_window={clip.kills_in_window} "
        f"my_kills={clip.my_kills_in_window} multikill={clip.multikill} "
        f"duration_s={clip.duration_s} audio_peak_rms={clip.audio_peak_rms} "
        f"reasons={clip.reasons}"
    )
    payload = json.dumps({
        "model": str(model).split("/")[-1],  # tolerate "opencode/..." names
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0},
    }).encode("utf-8")
    req = urllib.request.Request(
        "http://127.0.0.1:11434/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        text = str(data.get("response", "")).strip()
        # extract first number
        import re as _re
        m = _re.search(r"(\d+(?:\.\d+)?)", text)
        if not m:
            return None
        val = float(m.group(1))
        return max(0.0, min(10.0, val))
    except Exception:
        return None


def score_highlight(hl, champ: Optional[str], queue_id: Optional[int], audio_peak: Optional[float]) -> ScoredClip:
    score = 0.0
    reasons: list[str] = []
    # fight density
    score += min(hl.kills, 10) * 1.2
    reasons.append(f"kills_in_window={hl.kills}")
    # streamer impact
    score += hl.my_kills_in_window * 1.8
    if hl.my_kills_in_window:
        reasons.append(f"my_kills={hl.my_kills_in_window}")
    if hl.multikill:
        score += 2.5
        reasons.append("multikill")
    # audio excitement (normalized loosely)
    if audio_peak is not None:
        bonus = min(3.0, audio_peak * 20.0)
        score += bonus
        reasons.append(f"audio_peak={audio_peak:.4f}")
    # slight preference for non-empty action
    if hl.kills == 0:
        score -= 2.0
        reasons.append("no_kills_penalty")
    return ScoredClip(
        match_id=hl.match_id,
        champion=champ,
        queue_id=queue_id,
        start_s=hl.start_s,
        end_s=hl.end_s,
        peak_s=hl.peak_s,
        duration_s=round(hl.end_s - hl.start_s, 2),
        kills_in_window=hl.kills,
        kills_total_game=hl.kills_total_game,
        my_kills_in_window=hl.my_kills_in_window,
        multikill=hl.multikill,
        audio_peak_rms=(round(audio_peak, 5) if audio_peak is not None else None),
        score=round(score, 3),
        reasons=reasons,
    )


def curate_vod(cfg: Config, vod_path: str | Path, games: list, riot: RiotClient, puuid: str,
               window_s: float = 45.0, ai_score: bool = False) -> list[ScoredClip]:
    clips: list[ScoredClip] = []
    for g in games:
        match = riot.match(g.match_id)
        timeline = riot.timeline(g.match_id)
        hl = pick_highlight(match, timeline, puuid, g.vod_start_s, g.vod_end_s, window_s=window_s)
        if hl is None:
            continue
        champ = (participant(match, puuid) or {}).get("championName")
        try:
            audio_peak = _clip_audio_peak(cfg, vod_path, hl.start_s, hl.end_s)
        except Exception:
            audio_peak = None
        clip = score_highlight(hl, champ, g.queue_id, audio_peak)
        if ai_score:
            ms = try_model_score(cfg, clip)
            if ms is not None:
                # blend: keep deterministic as base, add model signal
                clip.score = round(clip.score * 0.7 + ms * 1.5, 3)
                clip.reasons = clip.reasons + [f"model={ms:.1f}"]
            else:
                clip.reasons = clip.reasons + ["model=unavailable"]
        clips.append(clip)
    clips.sort(key=lambda c: c.score, reverse=True)
    return clips


def save_ranked(cfg: Config, clips: list[ScoredClip], name: str = "ranked_clips.json") -> Path:
    out = Path(cfg.paths.work_dir) / name
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps([asdict(c) for c in clips], indent=2), encoding="utf-8")
    return out
