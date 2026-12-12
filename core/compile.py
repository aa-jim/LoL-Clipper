"""Compilation builder: concatenate rendered shorts into one video."""
from __future__ import annotations

from pathlib import Path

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
