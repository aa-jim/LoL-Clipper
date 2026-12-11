"""Vertical 1080x1920 composition (M3 baseline + M5 tracking).

Layout:
  top  1080x1420  tracked/centered gameplay crop (native-res, panel-aspect)
  bottom 1080x500 facecam crop, or blurred zoomed gameplay fill if no cam
Optionally burns an .ass caption file and a hook banner.

When `track_keyframes` is provided (M5), the gameplay crop centre moves over
time via a piecewise-linear FFmpeg expression; otherwise a static centred crop
is used (M3 behaviour, unchanged).
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from .config_loader import Config
from .ffmpeg_utils import ffprobe_media, run
from .track import TrackPoint, build_crop_expr


def _even(n: float) -> int:
    n = int(round(n))
    return n if n % 2 == 0 else n - 1


def compute_game_crop(
    src_w: int, src_h: int, panel_w: int, panel_h: int, clarity_zoom: bool = True
) -> tuple[int, int, int, int]:
    """Return (x, y, w, h) crop in source pixels that matches the panel aspect."""
    panel_aspect = panel_w / panel_h
    if clarity_zoom:
        crop_h = src_h
        crop_w = _even(crop_h * panel_aspect)
        if crop_w > src_w:
            crop_w = _even(src_w)
            crop_h = _even(crop_w / panel_aspect)
            if crop_h > src_h:
                crop_h = src_h
    else:
        # true 9:16
        crop_h = src_h
        crop_w = _even(crop_h * 9 / 16)
    x = max(0, (src_w - crop_w) // 2)
    y = max(0, (src_h - crop_h) // 2)
    return x, y, crop_w, crop_h


def render_short(
    cfg: Config,
    vod_path: str | Path,
    start_s: float,
    duration_s: float,
    out_path: str | Path,
    facecam_box: Optional[tuple[int, int, int, int]] = None,
    ass_path: Optional[str | Path] = None,
    hook_text: Optional[str] = None,
    track_keyframes: Optional[list[TrackPoint]] = None,
) -> Path:
    ffmpeg = cfg.ffmpeg_path()
    info = ffprobe_media(cfg.ffprobe_path(), vod_path)
    src_w, src_h = int(info["width"]), int(info["height"])

    panel_w, panel_h = [int(x) for x in cfg.layout.gameplay_panel]
    out_w, out_h = int(cfg.layout.output_width), int(cfg.layout.output_height)
    clarity = bool(cfg.layout.clarity_zoom)
    cam = cfg.facecam
    use_cam = bool(cam.enabled and (cam.w and cam.h)) or facecam_box is not None

    cx, cy, cw, ch = compute_game_crop(src_w, src_h, panel_w, panel_h, clarity)

    filters: list[str] = []
    # gameplay panel: time-varying tracked crop when keyframes given, else static
    use_track = bool(track_keyframes) and bool(getattr(cfg, "tracking", None) and getattr(cfg.tracking, "enabled", True))
    if use_track and track_keyframes:
        x_expr = build_crop_expr(track_keyframes, src_w, cw, axis="x")
        y_expr = build_crop_expr(track_keyframes, src_h, ch, axis="y")
        filters.append(
            f"[0:v]crop={cw}:{ch}:x='{x_expr}':y='{y_expr}',scale={panel_w}:{panel_h}:flags=lanczos,setsar=1[game]"
        )
    else:
        filters.append(
            f"[0:v]crop={cw}:{ch}:{cx}:{cy},scale={panel_w}:{panel_h}:flags=lanczos,setsar=1[game]"
        )
    # blurred full-frame background
    filters.append(
        f"[0:v]scale={out_w}:{out_h}:force_original_aspect_ratio=increase,"
        f"crop={out_w}:{out_h},boxblur=20:5,setsar=1[bg]"
    )
    filters.append("[bg][game]overlay=0:0[base]")

    last = "[base]"
    if use_cam:
        if facecam_box:
            fcx, fcy, fcw, fch = facecam_box
        else:
            fcx, fcy, fcw, fch = int(cam.x), int(cam.y), int(cam.w), int(cam.h)
        filters.append(
            f"[0:v]crop={fcw}:{fch}:{fcx}:{fcy},scale={out_w}:{out_h - panel_h}:flags=lanczos,setsar=1[cam]"
        )
        filters.append(f"[base][cam]overlay=0:{panel_h}[withcam]")
        last = "[withcam]"

    if ass_path:
        ass = str(ass_path).replace("\\", "/").replace(":", "\\:")
        filters.append(f"{last}ass='{ass}'[vsub]")
        last = "[vsub]"

    if hook_text:
        text = hook_text.replace("'", "").replace(":", "\\:")
        filters.append(
            f"{last}drawtext=text='{text}':fontsize=72:fontcolor=white:borderw=6:"
            f"bordercolor=black:x=(w-text_w)/2:y=80:enable='lt(t,{cfg.hook_banner_seconds})'[vhook]"
        )
        last = "[vhook]"

    if last != "[base]":
        filters.append(f"{last}null[outv]")
    else:
        filters.append("[base]null[outv]")

    outp = Path(out_path)
    outp.parent.mkdir(parents=True, exist_ok=True)
    encoder = cfg.ffmpeg.encoder
    cmd = [
        ffmpeg, "-y",
        "-ss", f"{start_s:.3f}", "-i", str(vod_path), "-t", f"{duration_s:.3f}",
        "-filter_complex", ";".join(filters),
        "-map", "[outv]", "-map", "0:a?",
        "-c:v", encoder,
    ]
    if encoder == "libx264":
        cmd += ["-crf", str(cfg.ffmpeg.crf), "-preset", str(cfg.ffmpeg.preset)]
    elif encoder == "h264_nvenc":
        cmd += ["-cq", str(cfg.ffmpeg.crf)]
    elif encoder == "h264_amf":
        cmd += ["-quality", "balanced"]
    cmd += [
        "-pix_fmt", "yuv420p", "-r", "30",
        "-c:a", "aac", "-b:a", "128k",
        str(outp),
    ]
    run(cmd)
    return outp
