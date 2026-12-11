"""Abort if a target drive is low on free space before a heavy run."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config_loader import load_config


def _drive_root(path: str) -> str:
    return Path(path).anchor or path


def check(label: str, path: str, need_gb: float) -> bool:
    root = _drive_root(path)
    try:
        free_gb = shutil.disk_usage(root).free / 1e9
    except OSError as exc:
        print(f"{label}: unable to read {root} ({exc})")
        return False
    status = "OK" if free_gb >= need_gb else "LOW"
    print(f"{label}: {free_gb:.1f} GB free on {root} (need {need_gb:.1f} GB) [{status}]")
    return free_gb >= need_gb


def main() -> int:
    cfg = load_config()
    need = float(sys.argv[1]) if len(sys.argv) > 1 else 8.0
    checks = [
        check("input_vods", cfg.paths.input_vods, need),
        check("work_dir", cfg.paths.work_dir, need),
        check("output_shorts", cfg.paths.output_shorts, need / 4),
    ]
    ok = all(checks)
    print("SPACE OK" if ok else "SPACE LOW")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
