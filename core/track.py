"""Dynamic tracking camera (M5).

One-euro smoothed crop center that follows the streamer champion
(`tracking.long_range`) and holds on kill events, with a static centre
fallback. Pure Python, zero new deps. Emits time-varying crop keyframes
consumed by `core.render.render_short`.

Anchor invariant from AGENTS.md still applies: all times here are VOD/game
seconds, never MP4 creation_time.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .config_loader import Config


@dataclass
class TrackPoint:
    t: float        # seconds (VOD/game time)
    cx: float       # source-pixel crop center x
    cy: float       # source-pixel crop center y


class OneEuroFilter:
    """One-euro filter for smoothing a scalar signal over irregular time."""

    def __init__(self, min_cutoff: float = 1.0, beta: float = 0.0,
                 d_cutoff: float = 1.0) -> None:
        self.min_cutoff = min_cutoff
        self.beta = beta
        self.d_cutoff = d_cutoff
        self._x_prev: Optional[float] = None
        self._t_prev: Optional[float] = None
        self._dx_prev: float = 0.0

    def _alpha(self, cutoff: float, dt: float) -> float:
        if cutoff <= 0 or dt <= 0:
            return 1.0
        tau = 1.0 / (2.0 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    def filter(self, t: float, x: float) -> float:
        if self._t_prev is None:
            self._t_prev = t
            self._x_prev = x
            self._dx_prev = 0.0
            return x
        dt = max(t - self._t_prev, 1e-6)

        alpha = self._alpha(self.min_cutoff, dt)
        x_f = alpha * x + (1.0 - alpha) * self._x_prev

        dx = (x - self._x_prev) / dt
        alpha_d = self._alpha(self.d_cutoff, dt)
        dx_hat = alpha_d * dx + (1.0 - alpha_d) * self._dx_prev

        cutoff = self.min_cutoff + self.beta * abs(dx_hat)
        alpha = self._alpha(cutoff, dt)
        x_f = alpha * x + (1.0 - alpha) * self._x_prev

        self._t_prev = t
        self._x_prev = x_f
        self._dx_prev = dx_hat
        return x_f


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def streamer_position_samples(timeline: dict, puuid: str, match: dict) -> list[tuple[float, float, float]]:
    """Return [(t_s, x, y)] source-pixel positions of the streamer champion.

    Gracefully returns [] when participant frames / positions are absent.
    """
    from .riot_client import participant_id  # local import to avoid cycles

    pid = participant_id(match, puuid)
    if pid is None:
        return []
    samples: list[tuple[float, float, float]] = []
    for frame in timeline.get("info", {}).get("frames", []):
        t = float(frame.get("timestamp", 0)) / 1000.0
        pf = frame.get("participantFrames", {}).get(str(pid))
        if not pf:
            continue
        pos = pf.get("position") or {}
        x = pos.get("x")
        y = pos.get("y")
        if x is None or y is None:
            continue
        samples.append((t, float(x), float(y)))
    samples.sort(key=lambda s: s[0])
    return samples


def kill_times(timeline: dict, puuid: str, match: dict) -> list[float]:
    """Return game-time seconds of kills involving the streamer (killer or victim)."""
    from .riot_client import participant_id, kill_events  # local import

    pid = participant_id(match, puuid)
    out: list[float] = []
    for ev in kill_events(timeline):
        if pid is None:
            break
        if ev.get("killerId") == pid or ev.get("victimId") == pid:
            out.append(float(ev.get("timestamp", 0)) / 1000.0)
    return sorted(set(out))


def _position_at(samples: list[tuple[float, float, float]], t: float) -> Optional[tuple[float, float]]:
    """Linear-interpolate (x, y) at time t from sorted samples; None if out of range."""
    if not samples:
        return None
    if t <= samples[0][0]:
        return samples[0][1], samples[0][2]
    if t >= samples[-1][0]:
        return samples[-1][1], samples[-1][2]
    lo, hi = 0, len(samples) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if samples[mid][0] <= t:
            lo = mid
        else:
            hi = mid
    (t0, x0, y0), (t1, x1, y1) = samples[lo], samples[hi]
    if t1 == t0:
        return x0, y0
    f = (t - t0) / (t1 - t0)
    return x0 + (x1 - x0) * f, y0 + (y1 - y0) * f


def motion_centroid_samples(
    ffmpeg: str,
    vod_path: str,
    start_s: float,
    duration_s: float,
    src_w: int,
    src_h: int,
    crop_w: int,
    crop_h: int,
    sample_fps: float = 1.0,
    action_times: Optional[list[float]] = None,
    mode: str = "smart",
    max_offset_x: float = 140.0,
    max_offset_y: float = 60.0,
    deadzone_x: float = 28.0,
    deadzone_y: float = 18.0,
    action_window_s: float = 6.0,
) -> list[tuple[float, float, float]]:
    """Return [(clip_t, cx, cy)] based on masked frame-difference motion centroid.

    Adaptive/safe: masks HUD/minimap/chat regions, applies confidence+deadzone,
    and (in smart mode) only nudges near action timestamps; otherwise holds center.
    Returns clip-relative times (0..duration_s). Empty list on failure.
    """
    import subprocess
    import numpy as np

    w_s, h_s = 320, 180  # small analysis size
    try:
        cmd = [
            ffmpeg, "-y",
            "-ss", f"{start_s:.3f}", "-i", str(vod_path), "-t", f"{duration_s:.3f}",
            "-vf", f"fps={sample_fps},scale={w_s}:{h_s},format=gray",
            "-f", "rawvideo", "-pix_fmt", "gray",
            "pipe:1",
        ]
        res = subprocess.run(cmd, capture_output=True)
        if res.returncode != 0 or not res.stdout:
            return []
        frame_size = w_s * h_s
        n = len(res.stdout) // frame_size
        if n < 2:
            return []
        buf = np.frombuffer(res.stdout[: n * frame_size], dtype=np.uint8)
        frames = buf.reshape((n, h_s, w_s)).astype(np.float32)

        # Mask out common LoL HUD areas (minimap bottom-right, top bars, bottom ability bar, chat left side).
        mask = np.ones((h_s, w_s), dtype=np.float32)
        mask[: int(h_s * 0.10), :] = 0.0                 # top HUD
        mask[int(h_s * 0.82):, :] = 0.0                  # bottom ability/item bar
        mask[int(h_s * 0.70):, int(w_s * 0.76):] = 0.0    # minimap region
        mask[int(h_s * 0.55):, : int(w_s * 0.18)] = 0.0   # chat/left lower UI

        scale_x = src_w / float(w_s)
        scale_y = src_h / float(h_s)
        cx0 = src_w / 2.0
        cy0 = src_h / 2.0
        min_cx = crop_w / 2.0
        max_cx = src_w - crop_w / 2.0
        min_cy = crop_h / 2.0
        max_cy = src_h - crop_h / 2.0
        max_offset_x = min(cx0 - min_cx, max_cx - cx0, float(max_offset_x))
        max_offset_y = min(cy0 - min_cy, max_cy - cy0, float(max_offset_y))

        action_times = sorted(float(t) for t in (action_times or []))

        def near_action(t: float) -> bool:
            # action_times are clip-relative seconds
            return any(abs(t - a) <= action_window_s for a in action_times)

        samples: list[tuple[float, float, float]] = []
        prev = frames[0]
        last_x, last_y = cx0, cy0
        for i in range(n):
            t = i / sample_fps
            if i == 0:
                samples.append((t, cx0, cy0))
                continue
            cur = frames[i]
            diff = np.abs(cur - prev) * mask
            prev = cur

            # In smart mode, only nudge near action; otherwise ease/hold center.
            if mode == "off":
                samples.append((t, cx0, cy0))
                continue
            if mode == "smart":
                if not action_times:
                    # no known action -> safest is center
                    last_x = cx0 + (last_x - cx0) * 0.6
                    last_y = cy0 + (last_y - cy0) * 0.6
                    samples.append((t, last_x, last_y))
                    continue
                if not near_action(t):
                    last_x = cx0 + (last_x - cx0) * 0.6
                    last_y = cy0 + (last_y - cy0) * 0.6
                    samples.append((t, last_x, last_y))
                    continue

            total = float(diff.sum())
            if total < 1e-3:
                samples.append((t, last_x, last_y))
                continue
            col_mass = diff.sum(axis=0)
            row_mass = diff.sum(axis=1)
            denom_x = float(col_mass.sum())
            denom_y = float(row_mass.sum())
            if denom_x <= 0 or denom_y <= 0:
                samples.append((t, last_x, last_y))
                continue

            # Confidence: how concentrated is the motion? (peak/mean ratio)
            col_mean = float(col_mass.mean()) + 1e-6
            row_mean = float(row_mass.mean()) + 1e-6
            conf_x = float(col_mass.max()) / col_mean
            conf_y = float(row_mass.max()) / row_mean
            if conf_x < 1.35 and conf_y < 1.35:
                # diffuse/noisy motion -> hold center
                last_x = cx0 + (last_x - cx0) * 0.7
                last_y = cy0 + (last_y - cy0) * 0.7
                samples.append((t, last_x, last_y))
                continue

            x_c = float((np.arange(w_s, dtype=np.float32) * col_mass).sum() / denom_x)
            y_c = float((np.arange(h_s, dtype=np.float32) * row_mass).sum() / denom_y)
            dx = _clamp(x_c * scale_x - cx0, -max_offset_x, max_offset_x)
            dy = _clamp(y_c * scale_y - cy0, -max_offset_y, max_offset_y)
            # deadzone to avoid jitter
            if abs(dx) < float(deadzone_x):
                dx = 0.0
            if abs(dy) < float(deadzone_y):
                dy = 0.0
            last_x, last_y = cx0 + dx, cy0 + dy
            samples.append((t, last_x, last_y))
        return samples
    except Exception:
        return []


class TrackingCamera:
    """Smoothly tracks a target crop center over time.

    Target (per sample time t):
      * long_range + position available  -> interpolated champion position,
        clamped to center_radius_px around frame centre.
      * within hold_s of a streamer kill -> hold last target (don't drift
        away mid-fight).
      * otherwise                        -> frame centre.
    Output is one-euro smoothed.
    """

    def __init__(self, cfg: Config, src_w: int, src_h: int,
                 crop_w: int, crop_h: int) -> None:
        tr = getattr(cfg, "tracking", None)
        self.enabled = bool(getattr(tr, "enabled", True)) if tr else True
        self.long_range = bool(getattr(tr, "long_range", True)) if tr else True
        self.center_radius = float(getattr(tr, "center_radius_px", 400)) if tr else 400.0
        self.hold_s = float(getattr(tr, "hold_s", 1.8)) if tr else 1.8
        self.ease_frames = int(getattr(tr, "ease_frames", 15)) if tr else 15

        self.src_w = float(src_w)
        self.src_h = float(src_h)
        self.crop_w = float(crop_w)
        self.crop_h = float(crop_h)
        self.cx0 = src_w / 2.0
        self.cy0 = src_h / 2.0

        # clamp so the crop never leaves the source frame
        self.min_cx = self.crop_w / 2.0
        self.max_cx = self.src_w - self.crop_w / 2.0
        self.min_cy = self.crop_h / 2.0
        self.max_cy = self.src_h - self.crop_h / 2.0

        # one cuttoff per axis; modest beta so movement is smooth but responsive
        self.fx = OneEuroFilter(min_cutoff=1.5, beta=0.7, d_cutoff=1.0)
        self.fy = OneEuroFilter(min_cutoff=1.5, beta=0.7, d_cutoff=1.0)

        self.position_samples: list[tuple[float, float, float]] = []
        self.kill_ts: list[float] = []
        self._last_held: Optional[tuple[float, float]] = None

    def add_positions(self, samples: list[tuple[float, float, float]]) -> None:
        self.position_samples.extend(samples)
        self.position_samples.sort(key=lambda s: s[0])

    def add_kills(self, ts: list[float]) -> None:
        self.kill_ts.extend(ts)
        self.kill_ts.sort()

    def _raw_target(self, t: float) -> tuple[float, float]:
        """Unsmoothed target centre (source pixels) at time t."""
        # recent kill -> hold last position (don't drift away from a fight)
        recently_killed = any(0 <= t - kt <= self.hold_s for kt in self.kill_ts)
        if recently_killed and self._last_held is not None:
            return self._last_held

        target: Optional[tuple[float, float]] = None
        if self.long_range:
            pos = _position_at(self.position_samples, t)
            if pos is not None:
                x, y = pos
                # clamp to a radius around frame centre so we never track off-screen
                dx = x - self.cx0
                dy = y - self.cy0
                mag = math.hypot(dx, dy)
                if mag > self.center_radius and mag > 0:
                    scale = self.center_radius / mag
                    x = self.cx0 + dx * scale
                    y = self.cy0 + dy * scale
                target = (x, y)
                self._last_held = target

        if target is None:
            # relax back to centre when no position / no recent kill
            target = (self.cx0, self.cy0)
            self._last_held = None

        return (_clamp(target[0], self.min_cx, self.max_cx),
                _clamp(target[1], self.min_cy, self.max_cy))

    def keyframes(self, clip_start: float, clip_end: float,
                  step: float = 0.5) -> list[TrackPoint]:
        """Return smoothed TrackPoints spanning [clip_start, clip_end]."""
        if not self.enabled:
            return [TrackPoint(clip_start, self.cx0, self.cy0),
                    TrackPoint(clip_end, self.cx0, self.cy0)]

        points: list[TrackPoint] = []
        t = clip_start
        # prime the filters at clip_start so smoothing is continuous
        x0, y0 = self._raw_target(clip_start)
        self.fx.filter(clip_start, x0)
        self.fy.filter(clip_start, y0)

        while t <= clip_end + 1e-6:
            x_raw, y_raw = self._raw_target(t)
            x_s = self.fx.filter(t, x_raw)
            y_s = self.fy.filter(t, y_raw)
            points.append(TrackPoint(t, x_s, y_s))
            t += step

        # always end on clip_end for a clean expression boundary
        if points and abs(points[-1].t - clip_end) > 1e-6:
            x_raw, y_raw = self._raw_target(clip_end)
            x_s = self.fx.filter(clip_end, x_raw)
            y_s = self.fy.filter(clip_end, y_raw)
            points.append(TrackPoint(clip_end, x_s, y_s))
        return points


def smooth_motion_keyframes(
    samples: list[tuple[float, float, float]],
    clip_start: float,
    clip_end: float,
    step: float = 0.5,
) -> list[TrackPoint]:
    """One-euro smooth clip-relative motion samples into dense keyframes.

    samples: [(clip_t, cx, cy)] in source pixels, clip_t starting at 0.
    """
    if not samples:
        return []
    fx = OneEuroFilter(min_cutoff=0.8, beta=0.4, d_cutoff=1.0)
    fy = OneEuroFilter(min_cutoff=0.8, beta=0.4, d_cutoff=1.0)
    samples = sorted(samples, key=lambda s: s[0])

    def sample_at(t: float) -> tuple[float, float]:
        if t <= samples[0][0]:
            return samples[0][1], samples[0][2]
        if t >= samples[-1][0]:
            return samples[-1][1], samples[-1][2]
        lo, hi = 0, len(samples) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if samples[mid][0] <= t:
                lo = mid
            else:
                hi = mid
        (t0, x0, y0), (t1, x1, y1) = samples[lo], samples[hi]
        if abs(t1 - t0) < 1e-9:
            return x1, y1
        f = (t - t0) / (t1 - t0)
        return x0 + (x1 - x0) * f, y0 + (y1 - y0) * f

    # prime filters
    x0, y0 = sample_at(0.0)
    fx.filter(0.0, x0)
    fy.filter(0.0, y0)

    points: list[TrackPoint] = []
    t = 0.0
    end = max(clip_end - clip_start, 0.0)
    while t <= end + 1e-6:
        x_raw, y_raw = sample_at(t)
        points.append(TrackPoint(t=round(t, 3), cx=fx.filter(t, x_raw), cy=fy.filter(t, y_raw)))
        t += step
    if not points or abs(points[-1].t - end) > 1e-6:
        x_raw, y_raw = sample_at(end)
        points.append(TrackPoint(t=round(end, 3), cx=fx.filter(end, x_raw), cy=fy.filter(end, y_raw)))
    return points


def build_crop_expr(points: list[TrackPoint], src_limit: float, crop_size: float,
                    axis: str = "x") -> str:
    """Build an FFmpeg expression giving piecewise-linear crop centre over t.

    axis: 'x' or 'y' selects which TrackPoint field to use.
    Values are clamped to keep the crop inside [0, src_limit]. After the last
    keyframe the last value is held.
    """
    if not points:
        return f"{src_limit / 2.0}"

    half = crop_size / 2.0
    lo = half
    hi = src_limit - half
    if hi < lo:
        hi = lo

    def val(p: TrackPoint) -> float:
        return p.cx if axis == "x" else p.cy

    pts = [(p.t, _clamp(val(p), lo, hi)) for p in points]
    pts.sort(key=lambda p: p[0])

    def seg(i: int) -> str:
        t0, v0 = pts[i]
        t1, v1 = pts[i + 1]
        dt = t1 - t0
        if abs(dt) < 1e-9:
            return f"{v1:.3f}"
        # piecewise-linear interpolation: v0 + (v1-v0)*(t-t0)/(t1-t0)
        return f"({v0:.3f}+({v1:.3f}-{v0:.3f})*(t-{t0:.6f})/{dt:.6f})"

    # nested ifs: innermost = last segment, outermost = first segment.
    # ffmpeg expression if() uses commas: if(cond, then, else)
    expr = f"{pts[-1][1]:.3f}"
    for i in range(len(pts) - 2, -1, -1):
        t_next = pts[i + 1][0]
        expr = f"if(lt(t,{t_next:.6f}),{seg(i)},{expr})"
    return expr
