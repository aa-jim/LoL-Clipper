"""Inspect a VOD's real resolution/fps/duration/creation metadata."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config_loader import load_config
from core.ffmpeg_utils import ffprobe_media


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: python scripts/inspect_vod.py <video>")
        return 1
    cfg = load_config()
    info = ffprobe_media(cfg.ffprobe_path(), sys.argv[1])
    print(f"file: {sys.argv[1]}")
    for key, val in info.items():
        print(f"  {key}: {val}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
