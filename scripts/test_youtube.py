"""Resolve a YouTube VOD's actual stream-start (anchor) time."""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config_loader import load_config
from core.youtube_client import get_actual_start, parse_video_id


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: python scripts/test_youtube.py <url_or_id>")
        return 1
    cfg = load_config()
    url = sys.argv[1]
    vid = parse_video_id(url)
    key = os.environ.get("YOUTUBE_API_KEY", "").strip() or None

    modes = (["api"] if key else []) + ["page"]
    for mode in modes:
        try:
            val = get_actual_start(url, key, mode)
        except Exception as exc:  # noqa: BLE001
            print(f"mode={mode} ERROR: {exc}")
            continue
        print(f"video_id={vid} mode={mode} actual_start={val}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
