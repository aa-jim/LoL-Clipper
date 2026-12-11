"""Render a quick vertical test clip from a VOD."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config_loader import load_config
from core.ffmpeg_utils import ffprobe_media
from core.render import compute_game_crop, render_short


def main() -> int:
    if len(sys.argv) < 4:
        print("usage: python scripts/render_test.py <vod> <start_s> <duration_s> [out.mp4]")
        return 1
    cfg = load_config()
    vod, start, dur = sys.argv[1], float(sys.argv[2]), float(sys.argv[3])
    out = sys.argv[4] if len(sys.argv) > 4 else str(Path(cfg.paths.output_shorts) / "test_vertical.mp4")

    info = ffprobe_media(cfg.ffprobe_path(), vod)
    panel_w, panel_h = [int(x) for x in cfg.layout.gameplay_panel]
    crop = compute_game_crop(int(info["width"]), int(info["height"]), panel_w, panel_h, bool(cfg.layout.clarity_zoom))
    print(f"source {info['width']}x{info['height']} -> crop {crop} -> panel {panel_w}x{panel_h} -> {cfg.layout.output_width}x{cfg.layout.output_height}")

    outp = render_short(cfg, vod, start, dur, out)
    print(f"wrote {outp}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
