"""Audio-hype ingest + candidate window building (M1, audio half).

No librosa needed: FFmpeg decodes to mono WAV, numpy computes 1s RMS, and a
rolling 90th-percentile threshold flags hype peaks. Visual banner/kill-feed
detection plugs in later via core.vision (optional heavy deps).
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

import numpy as np
import soundfile as sf

from .config_loader import Config
from .ffmpeg_utils import extract_audio_wav


@dataclass
class Candidate:
    start_s: float
    end_s: float
    peak_s: float
    peak_rms: float
    source: str


def audio_rms(wav_path: str | Path, window_s: float = 1.0) -> tuple[np.ndarray, np.ndarray]:
    data, sr = sf.read(str(wav_path), dtype="float32", always_2d=True)
    mono = data.mean(axis=1)
    win = max(1, int(sr * window_s))
    n = len(mono) // win
    rms = np.empty(n, dtype=np.float32)
    for i in range(n):
        chunk = mono[i * win:(i + 1) * win]
        rms[i] = float(np.sqrt(np.mean(chunk * chunk) + 1e-12))
    times = np.arange(n, dtype=np.float32) * window_s
    return times, rms


def rolling_percentile(x: np.ndarray, window: int, pct: float) -> np.ndarray:
    n = len(x)
    out = np.empty(n, dtype=np.float32)
    half = max(1, window // 2)
    for i in range(n):
        lo = max(0, i - half)
        hi = min(n, i + half + 1)
        out[i] = float(np.percentile(x[lo:hi], pct))
    return out


def detect_audio_peaks(
    times: np.ndarray,
    rms: np.ndarray,
    rolling_window_s: int = 60,
    percentile: float = 90.0,
    min_gap_s: float = 5.0,
) -> list[tuple[float, float]]:
    """Return [(time_s, rms)] local maxima above the rolling threshold."""
    if len(rms) == 0:
        return []
    window = max(1, int(rolling_window_s / max(1e-6, (times[1] - times[0])))) if len(times) > 1 else 60
    thr = rolling_percentile(rms, window, percentile)
    peaks: list[tuple[float, float]] = []
    last_t = -1e9
    for i in range(1, len(rms) - 1):
        if rms[i] >= thr[i] and rms[i] >= rms[i - 1] and rms[i] >= rms[i + 1]:
            t = float(times[i])
            if t - last_t >= min_gap_s:
                peaks.append((t, float(rms[i])))
                last_t = t
    return peaks


def build_candidates(
    peaks: list[tuple[float, float]],
    media_duration: Optional[float],
    pad_before_s: float = 25.0,
    pad_after_s: float = 12.0,
    merge_gap_s: float = 25.0,
    min_clip_s: float = 30.0,
    max_clip_s: float = 60.0,
    source: str = "audio",
) -> list[Candidate]:
    if not peaks:
        return []
    peaks = sorted(peaks)
    # merge nearby peaks into groups
    groups: list[list[tuple[float, float]]] = []
    for p in peaks:
        if groups and p[0] - groups[-1][-1][0] <= merge_gap_s:
            groups[-1].append(p)
        else:
            groups.append([p])

    cands: list[Candidate] = []
    for group in groups:
        peak_t, peak_rms = max(group, key=lambda x: x[1])
        start = peak_t - pad_before_s
        end = peak_t + pad_after_s
        if end - start < min_clip_s:
            extra = (min_clip_s - (end - start))
            start -= extra / 2
            end += extra / 2
        if end - start > max_clip_s:
            end = start + max_clip_s
        if media_duration is not None:
            start = max(0.0, start)
            end = min(media_duration, end)
        cands.append(
            Candidate(
                start_s=round(start, 2),
                end_s=round(end, 2),
                peak_s=round(peak_t, 2),
                peak_rms=round(peak_rms, 6),
                source=source,
            )
        )
    # drop tiny leftovers
    cands = [c for c in cands if (c.end_s - c.start_s) >= 10]
    return cands


def run_audio_ingest(cfg: Config, vod_path: str | Path, media_duration: Optional[float] = None) -> list[Candidate]:
    work = Path(cfg.paths.work_dir)
    wav = work / "audio.wav"
    extract_audio_wav(cfg.ffmpeg_path(), vod_path, wav, int(cfg.ffmpeg.audio_rate))

    det = cfg.detection
    times, rms = audio_rms(wav, float(det.audio_window_s))
    peaks = detect_audio_peaks(
        times,
        rms,
        rolling_window_s=int(det.rolling_window_s),
        percentile=float(det.percentile),
    )
    return build_candidates(
        peaks,
        media_duration,
        pad_before_s=float(det.pad_before_s),
        pad_after_s=float(det.pad_after_s),
        merge_gap_s=float(det.merge_gap_s),
        min_clip_s=float(det.min_clip_s),
        max_clip_s=float(det.max_clip_s),
    )


def save_candidates(cfg: Config, candidates: list[Candidate], name: str = "candidates.json") -> Path:
    out = Path(cfg.paths.work_dir) / name
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps([asdict(c) for c in candidates], indent=2), encoding="utf-8")
    return out
