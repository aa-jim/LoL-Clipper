"""Word-level caption generation with Faster-Whisper -> styled .ass (M3).

Transcribes a clip's audio on CPU and emits an ASS file where the currently
spoken word is highlighted (active-word pop), sized/placed per config.captions.
Run after apply_env() so the model cache lands on D: (HF_HOME).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .config_loader import Config
from .ffmpeg_utils import extract_audio_segment


@dataclass
class Word:
    start: float
    end: float
    text: str


def _ass_time(t: float) -> str:
    t = max(0.0, t)
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _clean(text: str) -> str:
    # ASS-safe: strip braces/backslashes and collapse whitespace
    return " ".join(text.replace("{", "").replace("}", "").replace("\\", "").split())


def transcribe_words(
    cfg: Config,
    vod_path: str | Path,
    start_s: float,
    duration_s: float,
    model_size: str = "tiny",
    language: str = "en",
) -> list[Word]:
    """Transcribe [start_s, start_s+duration_s] and return words in clip-relative time."""
    import numpy as np
    import soundfile as sf
    from faster_whisper import WhisperModel

    work = Path(cfg.paths.work_dir)
    wav = extract_audio_segment(
        cfg.ffmpeg_path(), vod_path, work / "caption_audio.wav", start_s, duration_s,
        sr=int(cfg.ffmpeg.audio_rate),
    )

    # Decode with soundfile and hand a numpy array to Whisper, which avoids PyAV
    # entirely (faster-whisper 1.2.x + PyAV 19 have an av.open() arg mismatch).
    data, sr = sf.read(str(wav), dtype="float32", always_2d=True)
    audio = data.mean(axis=1)
    if sr != 16000:
        raise RuntimeError(f"caption audio must be 16kHz, got {sr}")

    model = WhisperModel(model_size, device="cpu", compute_type="int8")

    def _collect(use_vad: bool) -> list[Word]:
        segments, _info = model.transcribe(
            audio,
            language=language,
            beam_size=1,
            vad_filter=use_vad,
            word_timestamps=True,
        )
        out: list[Word] = []
        for seg in segments:
            for w in (seg.words or []):
                text = _clean(w.word)
                if not text:
                    continue
                # audio array starts at clip t=0, so word times are already clip-relative
                out.append(Word(start=float(w.start), end=float(w.end), text=text))
        # clamp to clip bounds
        clipped: list[Word] = []
        for w in out:
            s = max(0.0, min(duration_s, w.start))
            e = max(s + 0.05, min(duration_s, w.end))
            clipped.append(Word(start=s, end=e, text=w.text))
        return clipped

    words = _collect(use_vad=True)
    if not words:
        # VAD can miss quiet/overlaid speech; retry without it.
        words = _collect(use_vad=False)
    return words


def build_ass(
    cfg: Config,
    words: list[Word],
    out_path: str | Path,
    width: int = 1080,
    height: int = 1920,
) -> Path:
    cap = cfg.captions
    font = getattr(cap, "font", "Montserrat ExtraBold")
    active = getattr(cap, "active_color", "&H0000FFFF")  # BGR in ASS: yellow
    margin_v = int(getattr(cap, "margin_v", 600))
    per_line = max(1, int(getattr(cap, "max_words_per_line", 4)))
    size = int(getattr(cap, "font_size", 68))

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{font},{size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,4,2,2,60,60,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    lines: list[str] = [header]
    n = len(words)
    i = 0
    while i < n:
        group = words[i:i + per_line]
        i += per_line
        if not group:
            continue
        for k, w in enumerate(group):
            ev_start = w.start
            ev_end = group[k + 1].start if k + 1 < len(group) else group[-1].end
            if ev_end <= ev_start:
                ev_end = ev_start + 0.18
            # render whole group, highlight word k
            parts = []
            for j, gw in enumerate(group):
                if j == k:
                    parts.append(f"{{\\c{active}}}{gw.text}{{\\c&H00FFFFFF&}}")
                else:
                    parts.append(gw.text)
            text = " ".join(parts)
            lines.append(
                f"Dialogue: 0,{_ass_time(ev_start)},{_ass_time(ev_end)},Cap,,0,0,0,,{text}"
            )

    outp = Path(out_path)
    outp.parent.mkdir(parents=True, exist_ok=True)
    outp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return outp


def make_captions(
    cfg: Config,
    vod_path: str | Path,
    start_s: float,
    duration_s: float,
    out_path: Optional[str | Path] = None,
    model_size: Optional[str] = None,
) -> Optional[Path]:
    """Return path to an .ass file, or None when no speech was detected."""
    model_size = model_size or getattr(cfg.captions, "model", "tiny")
    words = transcribe_words(cfg, vod_path, start_s, duration_s, model_size=model_size)
    if not words:
        return None
    out = out_path or (Path(cfg.paths.work_dir) / "captions.ass")
    return build_ass(cfg, words, out)
