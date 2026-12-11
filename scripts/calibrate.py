"""Extract a frame for manual facecam/crop calibration.

Usage:
  python scripts/calibrate.py "<vod>" [--ss 400] [--out temp/calibrate.jpg]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config_loader import load_config
from core.ffmpeg_utils import run


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("vod")
    ap.add_argument("--ss", type=float, default=400.0, help="Timestamp (seconds)")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    cfg = load_config()
    out = Path(args.out or (Path(cfg.paths.work_dir) / f"calibrate_{int(args.ss)}s.jpg"))
    out.parent.mkdir(parents=True, exist_ok=True)
    run([cfg.ffmpeg_path(), "-y", "-ss", str(args.ss), "-i", args.vod,
         "-frames:v", "1", "-q:v", "2", str(out)])
    print(f"wrote {out}")
    print("Tip: open the image, note facecam box as x,y,w,h in source pixels, then set config.facecam or pass --facecam x,y,w,h")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
