"""Configuration loading + environment isolation.

Keeps the C: drive untouched by redirecting every temp/cache location used by
the pipeline (and its child processes) onto the configured D: work/cache dirs.
"""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _ns(obj: Any) -> Any:
    if isinstance(obj, dict):
        return SimpleNamespace(**{k: _ns(v) for k, v in obj.items()})
    if isinstance(obj, list):
        return [_ns(v) for v in obj]
    return obj


def as_mapping(obj: Any) -> dict:
    """Return a plain dict for config values (YAML maps become namespaces)."""
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return dict(obj)
    if isinstance(obj, SimpleNamespace):
        return {k: v for k, v in vars(obj).items() if not k.startswith("_")}
    return {}


class Config:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else PROJECT_ROOT / "config.yaml"
        with open(self.path, "r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
        self.raw = raw
        self._resolve_paths(raw)
        self.ns = _ns(raw)

    def _resolve_paths(self, raw: dict) -> None:
        p = raw.setdefault("paths", {})
        root = (self.path.parent / p.get("project_root", ".")).resolve()
        p["project_root"] = str(root)
        for key in ("bin_dir", "work_dir", "cache_dir"):
            if key in p:
                v = Path(p[key])
                p[key] = str(v if v.is_absolute() else (root / v))
        for key in ("input_vods", "output_shorts"):
            if key in p:
                v = Path(p[key])
                p[key] = str(v if v.is_absolute() else (root / v))

    def __getattr__(self, item: str) -> Any:
        if item in ("ns", "path", "raw"):
            raise AttributeError(item)
        return getattr(self.ns, item)

    def get(self, dotted: str, default: Any = None) -> Any:
        cur: Any = self.ns
        for part in dotted.split("."):
            cur = getattr(cur, part, None)
            if cur is None:
                return default
        return cur

    def ffmpeg_path(self) -> str:
        return str(Path(self.paths.project_root) / "bin" / "ffmpeg.exe")

    def ffprobe_path(self) -> str:
        return str(Path(self.paths.project_root) / "bin" / "ffprobe.exe")


def apply_env(cfg: Config) -> None:
    """Redirect TMP/caches to D: and put bin/ on PATH for child processes."""
    cache = Path(cfg.paths.cache_dir)
    work = Path(cfg.paths.work_dir)
    tmp = work / "tmp"
    redirects = {
        "TMP": tmp,
        "TEMP": tmp,
        "TMPDIR": tmp,
        "PIP_CACHE_DIR": cache / "pip",
        "HF_HOME": cache / "hf",
        "HUGGINGFACE_HUB_CACHE": cache / "hf" / "hub",
        "MPLCONFIGDIR": cache / "mpl",
        "GRADIO_TEMP_DIR": work / "gradio",
        "YOLO_CONFIG_DIR": cache / "ultralytics",
        "EASYOCR_MODULE_PATH": cache / "easyocr",
        "XDG_CACHE_HOME": cache / "xdg",
        "TORCH_HOME": cache / "torch",
    }
    for key, path in redirects.items():
        Path(path).mkdir(parents=True, exist_ok=True)
        os.environ[key] = str(path)

    bin_dir = str(cfg.paths.bin_dir)
    os.environ["PATH"] = bin_dir + os.pathsep + os.environ.get("PATH", "")
    # HF cache can't use symlinks on this Windows setup; quiet the warning.
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")


def load_config(path: str | Path | None = None) -> Config:
    """Load .env + config.yaml and apply environment isolation."""
    try:
        from dotenv import load_dotenv

        load_dotenv(PROJECT_ROOT / ".env", override=False)
    except Exception:
        pass
    cfg = Config(path)
    apply_env(cfg)
    return cfg


if __name__ == "__main__":
    c = load_config()
    print("project_root:", c.paths.project_root)
    print("input_vods  :", c.paths.input_vods)
    print("output_shorts:", c.paths.output_shorts)
    print("work_dir    :", c.paths.work_dir)
    print("cache_dir   :", c.paths.cache_dir)
    print("ffmpeg      :", c.ffmpeg_path())
    print("TEMP        :", os.environ.get("TEMP"))
