"""Thin FFmpeg/FFprobe helpers used across the pipeline."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Optional, Sequence


def run(cmd: Sequence[str], check: bool = True) -> subprocess.CompletedProcess:
    res = subprocess.run(
        list(cmd),
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and res.returncode != 0:
        tail = (res.stderr or "")[-2000:]
        raise RuntimeError(f"Command failed ({res.returncode}): {cmd}\n{tail}")
    return res


def ffprobe_media(ffprobe: str, path: str | Path) -> dict:
    """Return width/height/fps/duration/has_audio/creation_time/codec."""
    cmd = [
        ffprobe, "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ]
    data = json.loads(run(cmd).stdout or "{}")
    info = {
        "width": None, "height": None, "fps": None, "duration": None,
        "has_audio": False, "creation_time": None, "codec": None,
    }
    for s in data.get("streams", []):
        if s.get("codec_type") == "video" and info["width"] is None:
            info["width"] = s.get("width")
            info["height"] = s.get("height")
            info["codec"] = s.get("codec_name")
            rate = s.get("avg_frame_rate") or s.get("r_frame_rate")
            if rate and rate != "0/0":
                num, den = rate.split("/")
                if den and int(den):
                    info["fps"] = round(int(num) / int(den), 3)
        if s.get("codec_type") == "audio":
            info["has_audio"] = True
    fmt = data.get("format", {})
    if fmt.get("duration"):
        info["duration"] = float(fmt["duration"])
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    info["creation_time"] = tags.get("creation_time")
    return info


def extract_audio_wav(ffmpeg: str, vod: str | Path, out_wav: str | Path, sr: int = 16000) -> Path:
    out = Path(out_wav)
    out.parent.mkdir(parents=True, exist_ok=True)
    run([ffmpeg, "-y", "-i", str(vod), "-vn", "-ac", "1", "-ar", str(sr),
         "-c:a", "pcm_s16le", str(out)])
    return out


def extract_audio_segment(
    ffmpeg: str,
    vod: str | Path,
    out_wav: str | Path,
    start: float,
    duration: float,
    sr: int = 16000,
) -> Path:
    """Decode a mono WAV for just [start, start+duration] (accurate seek)."""
    out = Path(out_wav)
    out.parent.mkdir(parents=True, exist_ok=True)
    run([ffmpeg, "-y", "-ss", f"{start:.3f}", "-i", str(vod), "-t", f"{duration:.3f}",
         "-vn", "-ac", "1", "-ar", str(sr), "-c:a", "pcm_s16le", str(out)])
    return out


def extract_frames(
    ffmpeg: str,
    vod: str | Path,
    out_dir: str | Path,
    fps: float,
    crop: Optional[tuple[int, int, int, int]] = None,
    scale_width: Optional[int] = None,
    start: Optional[float] = None,
    duration: Optional[float] = None,
) -> list[Path]:
    """Dump sparse JPEG frames (optionally cropped/scaled) for cheap CV."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    vf: list[str] = []
    if crop:
        x, y, w, h = crop
        vf.append(f"crop={w}:{h}:{x}:{y}")
    if scale_width:
        vf.append(f"scale={scale_width}:-2")
    vf.append(f"fps={fps}")
    cmd: list[str] = [ffmpeg, "-y"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", str(vod)]
    if duration is not None:
        cmd += ["-t", f"{duration:.3f}"]
    pattern = str(out / "f_%08d.jpg")
    cmd += ["-vf", ",".join(vf), "-q:v", "3", pattern]
    run(cmd)
    return sorted(out.glob("f_*.jpg"))


def cut_clip(
    ffmpeg: str,
    vod: str | Path,
    start: float,
    dur: float,
    out: str | Path,
    reencode: bool = False,
    crf: int = 23,
) -> Path:
    """Keyframe-safe cut. reencode=True gives accurate trims; else stream-copy."""
    outp = Path(out)
    outp.parent.mkdir(parents=True, exist_ok=True)
    cmd: list[str] = [ffmpeg, "-y", "-ss", f"{start:.3f}", "-i", str(vod), "-t", f"{dur:.3f}"]
    if reencode:
        cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", str(crf), "-c:a", "aac"]
    else:
        cmd += ["-c", "copy", "-avoid_negative_ts", "make_zero"]
    cmd += [str(outp)]
    run(cmd)
    return outp
