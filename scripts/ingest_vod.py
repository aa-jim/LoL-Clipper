"""Run audio-hype ingest on a VOD and emit candidate windows."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config_loader import load_config
from core.ffmpeg_utils import ffprobe_media
from core.ingest import run_audio_ingest, save_candidates


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: python scripts/ingest_vod.py <vod_path>")
        return 1
    cfg = load_config()
    vod = sys.argv[1]
    info = ffprobe_media(cfg.ffprobe_path(), vod)
    print(f"VOD: {info.get('width')}x{info.get('height')} @ {info.get('fps')}fps, {info.get('duration')}s")
    cands = run_audio_ingest(cfg, vod, info.get("duration"))
    print(f"Candidates: {len(cands)}")
    for c in cands[:20]:
        print(f"  {c.start_s:8.1f} - {c.end_s:8.1f}s  peak={c.peak_s:8.1f}s rms={c.peak_rms:.4f}")
    out = save_candidates(cfg, cands)
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
