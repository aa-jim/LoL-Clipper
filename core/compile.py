"""Compilation builder: concatenate rendered shorts into one video.

Two modes:
  - concat_videos(): stitch already-rendered clips back-to-back, unchanged
    (used by the old "render N full clips then merge" path).
  - plan_compilation() + render_compilation_clip(): a "best-of" compilation
    that fits a target TOTAL duration by trimming each selected highlight
    down to a short peak-centered window, instead of using its full
    (pre-roll + payoff) render window. Clip count is chosen automatically
    within [min_clips, max_clips] and each clip's length is clamped to
    [clip_min_s, clip_max_s]; when the target duration doesn't divide evenly,
    a clip is added or dropped (never squeezed/stretched past the clamp) --
    ties prefer more (shorter) clips.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .config_loader import Config
from .ffmpeg_utils import run


def concat_videos(cfg: Config, clips: list[Path], out_path: str | Path, reencode: bool = True) -> Path:
    """Concatenate mp4 clips into one 1080x1920 compilation."""
    if not clips:
        raise ValueError("No clips to compile")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    work = Path(cfg.paths.work_dir)
    work.mkdir(parents=True, exist_ok=True)
    list_file = work / "concat_list.txt"
    # ffmpeg concat demuxer needs escaped single quotes
    lines = []
    for c in clips:
        p = str(Path(c).resolve()).replace("'", "'\\''")
        lines.append(f"file '{p}'")
    list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    ffmpeg = cfg.ffmpeg_path()
    cmd = [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(list_file)]
    if reencode:
        encoder = cfg.ffmpeg.encoder
        cmd += ["-c:v", encoder]
        if encoder == "libx264":
            cmd += ["-crf", str(cfg.ffmpeg.crf), "-preset", str(cfg.ffmpeg.preset)]
        elif encoder == "h264_nvenc":
            cmd += ["-cq", str(cfg.ffmpeg.crf)]
        elif encoder == "h264_amf":
            cmd += ["-quality", "balanced"]
        cmd += ["-pix_fmt", "yuv420p", "-r", "30", "-c:a", "aac", "-b:a", "128k"]
    else:
        cmd += ["-c", "copy"]
    cmd += [str(out)]
    run(cmd)
    return out


@dataclass
class CompilationPick:
    """One highlight trimmed down to a short peak-centered window for a best-of reel.

    start_s/end_s are VOD seconds (same coordinate space as Highlight/ScoredClip),
    clamped inside the source highlight's own [start_s, end_s] so a compilation
    clip never shows footage outside what was already judged a highlight.
    """
    source: object          # the original Highlight/ScoredClip-like object
    start_s: float
    end_s: float
    peak_s: float

    @property
    def duration_s(self) -> float:
        return round(self.end_s - self.start_s, 2)


def _peak_window(start_s: float, end_s: float, peak_s: float, dur: float) -> tuple[float, float]:
    """Center a `dur`-second window on peak_s, clamped inside [start_s, end_s].

    If the highlight itself is shorter than `dur`, the whole highlight is used.
    If the peak sits near an edge, the window shifts inward rather than
    spilling past the highlight's own bounds.
    """
    span = max(0.0, end_s - start_s)
    if span <= dur:
        return round(start_s, 2), round(end_s, 2)
    half = dur / 2.0
    w_start = peak_s - half
    w_end = peak_s + half
    if w_start < start_s:
        w_start = start_s
        w_end = w_start + dur
    if w_end > end_s:
        w_end = end_s
        w_start = w_end - dur
    return round(w_start, 2), round(w_end, 2)


def _best_clip_count(
    n_available: int,
    target_s: float,
    min_clips: int,
    max_clips: int,
    clip_min_s: float,
    clip_max_s: float,
) -> tuple[int, float]:
    """Return (clip_count, per_clip_duration) closest to target_s.

    per_clip = clamp(target_s / n, clip_min_s, clip_max_s) for each candidate
    n in [min_clips, max_clips] (also capped by n_available). Ties (equal
    distance from target_s) prefer the larger n -- i.e. extending the
    compilation with one more (shorter) clip over trimming down to fewer,
    longer ones.
    """
    lo = max(1, min_clips)
    hi = max(lo, min(max_clips, n_available))
    if hi < lo:
        hi = lo
    best_n, best_per, best_score = lo, clip_min_s, float("inf")
    for n in range(lo, hi + 1):
        per = target_s / n
        per = max(clip_min_s, min(clip_max_s, per))
        total = per * n
        score = abs(total - target_s)
        # tie-break: prefer larger n (more clips) -> use <= so later (bigger) n wins ties
        if score <= best_score:
            best_score = score
            best_n = n
            best_per = per
    return best_n, best_per


def plan_compilation(
    ranked,
    target_s: float = 50.0,
    min_clips: int = 3,
    max_clips: int = 10,
    clip_min_s: float = 4.0,
    clip_max_s: float = 12.0,
) -> list[CompilationPick]:
    """Select + trim top-ranked highlights to fit a target total duration.

    `ranked` must already be sorted best-first (e.g. by .value / .score) and
    each item must expose start_s/end_s/peak_s (Highlight or ScoredClip both
    qualify). Returns [] if `ranked` is empty.
    """
    items = list(ranked)
    if not items:
        return []
    n, per_clip = _best_clip_count(
        len(items), target_s, min_clips, max_clips, clip_min_s, clip_max_s
    )
    picks: list[CompilationPick] = []
    for hl in items[:n]:
        w_start, w_end = _peak_window(hl.start_s, hl.end_s, hl.peak_s, per_clip)
        picks.append(CompilationPick(source=hl, start_s=w_start, end_s=w_end, peak_s=hl.peak_s))
    return picks


def render_compilation_clips(
    cfg: Config,
    vod_path: str | Path,
    picks: list[CompilationPick],
    work_subdir: str = "compilation_clips",
) -> list[Path]:
    """Render each peak-trimmed pick as its own short clip (no captions/tracking).

    Kept deliberately simple/fast: static crop, no .ass, no hook banner -- a
    best-of reel is meant to be quick to produce and the clips are short
    enough that tracking/captions add little. Returns paths in pick order.
    """
    from .render import render_short

    out_dir = Path(cfg.paths.work_dir) / work_subdir
    out_dir.mkdir(parents=True, exist_ok=True)
    rendered: list[Path] = []
    for i, p in enumerate(picks):
        out = out_dir / f"comp_{i:02d}_{p.duration_s:.1f}s.mp4"
        render_short(cfg, vod_path, p.start_s, p.duration_s, out)
        rendered.append(out)
    return rendered


def build_best_of_compilation(
    cfg: Config,
    vod_path: str | Path,
    ranked,
    out_path: str | Path,
    target_s: float = 50.0,
    min_clips: int = 3,
    max_clips: int = 10,
    clip_min_s: float = 4.0,
    clip_max_s: float = 12.0,
) -> tuple[Path, list[CompilationPick]]:
    """End-to-end: plan picks, render each trimmed, concat into one video.

    Returns (output_path, picks) so callers can log/print what was selected
    (which match/label/duration each slot became).
    """
    picks = plan_compilation(ranked, target_s, min_clips, max_clips, clip_min_s, clip_max_s)
    if not picks:
        raise ValueError("No highlights available to build a compilation from")
    clips = render_compilation_clips(cfg, vod_path, picks)
    out = concat_videos(cfg, clips, out_path, reencode=True)
    return out, picks