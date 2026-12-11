"""One-command CLI for LoL Auto-Shorts (M6).

Usage:
  python scripts/cli.py align  <vod> <youtube>
  python scripts/cli.py curate <vod> <youtube> [--window 45] [--top 5]
  python scripts/cli.py render <vod> <youtube> [--window 45] [--all] [--top 1]
                                                [--no-captions] [--tracking|--no-tracking]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.align import align_vod, save_match_map
from core.config_loader import load_config
from core.curate import curate_vod, save_ranked
from core.ffmpeg_utils import ffprobe_media
from core.highlights import pick_highlight
from core.render import compute_game_crop, render_short
from core.riot_client import RiotClient, participant


def _riot(cfg):
    key = os.environ.get(cfg.riot.api_key_env, "").strip()
    if not key:
        raise RuntimeError(f"{cfg.riot.api_key_env} is missing (set it in .env)")
    return RiotClient(
        key,
        cfg.riot.platform,
        cfg.riot.routing,
        account_routing=getattr(cfg.riot, "account_routing", None),
        cache_dir=Path(cfg.paths.cache_dir) / "riot",
    )


def _hook_text(champ: str | None, hl) -> str:
    if hl.multikill and hl.my_kills_in_window >= 2:
        return f"{hl.my_kills_in_window}x KILLS"
    if hl.kills >= 3:
        return f"{hl.kills} KILLS IN {int(hl.end_s - hl.start_s)}s"
    if champ:
        return f"{champ.upper()} HIGHLIGHT"
    return "HIGHLIGHT"


def _infer_youtube_id(vod_path: str | Path) -> str | None:
    m = re.search(r"\[([A-Za-z0-9_-]{6,20})\]", Path(vod_path).name)
    return m.group(1) if m else None

def _parse_facecam(val: str | None):
    if not val:
        return None
    parts = [p.strip() for p in val.split(",")]
    if len(parts) != 4:
        raise ValueError("--facecam must be x,y,w,h")
    x, y, w, h = (int(float(p)) for p in parts)
    return (x, y, w, h)


def cmd_align(args) -> int:
    cfg = load_config()
    mm = align_vod(cfg, args.vod, args.youtube)
    for g in mm.games:
        status = "inside" if g.inside_vod else "OUTSIDE"
        print(
            f"  {g.match_id} {g.champion!s:<10} q={g.queue_id} "
            f"vod={g.vod_start_s:>7.1f}-{g.vod_end_s:<7.1f}s {status} conf={g.confidence}"
        )
    print(f"anchor={mm.anchor_utc} src={mm.anchor_source} "
          f"needs_review={mm.needs_review} trim_start={mm.trimmed_start} trim_end={mm.trimmed_end}")
    out = save_match_map(cfg, mm)
    print(f"wrote {out}")
    return 0 if mm.games else 1


def cmd_curate(args) -> int:
    cfg = load_config()
    mm = align_vod(cfg, args.vod, args.youtube)
    games = [g for g in mm.games if g.inside_vod]
    if not games:
        print("No fully-inside games to curate.")
        return 1
    riot = _riot(cfg)
    puuid = cfg.riot.streamer_puuid
    clips = curate_vod(cfg, args.vod, games, riot, puuid, window_s=args.window,
                       ai_score=bool(getattr(args, "ai_score", False)))
    out = save_ranked(cfg, clips)
    for i, c in enumerate(clips[: args.top], 1):
        print(f"  {i}. score={c.score:>6} {c.match_id} {c.champion!s:<9} "
              f"kills={c.kills_in_window} my={c.my_kills_in_window} multi={c.multikill} "
              f"vod={c.start_s:.0f}-{c.end_s:.0f}s reasons={c.reasons}")
    print(f"wrote {out}")
    return 0


def _render_one(cfg, vod: str, youtube: str | None, args) -> int:
    mm = align_vod(cfg, vod, youtube)
    games = [g for g in mm.games if g.inside_vod]
    if not games:
        print(f"  No fully-inside games to render for {vod}.")
        return 1

    out_dir = Path(args.out_dir or cfg.paths.output_shorts)
    out_dir.mkdir(parents=True, exist_ok=True)
    riot = _riot(cfg)
    puuid = cfg.riot.streamer_puuid

    picks = []
    for g in games:
        match = riot.match(g.match_id)
        timeline = riot.timeline(g.match_id)
        hl = pick_highlight(match, timeline, puuid, g.vod_start_s, g.vod_end_s, window_s=args.window)
        if hl is None:
            continue
        champ = (participant(match, puuid) or {}).get("championName")
        picks.append((g, hl, champ, match, timeline))
        print(f"  {g.match_id} {champ!s:<9} q={g.queue_id} "
              f"kills={hl.kills}/{hl.kills_total_game} my={hl.my_kills_in_window} "
              f"multi={hl.multikill} vod={hl.start_s:.0f}-{hl.end_s:.0f}s peak={hl.peak_s:.0f}s")

    if not picks:
        print("  No highlight picks found.")
        return 1

    picks.sort(key=lambda x: (x[1].multikill, x[1].my_kills_in_window, x[1].kills), reverse=True)
    selected = picks if args.all else picks[: max(1, args.top)]

    track_on = bool(getattr(cfg, "tracking", None) and cfg.tracking.enabled)
    if args.tracking:
        track_on = True
    if args.no_tracking:
        track_on = False

    for g, hl, champ, match, timeline in selected:
        dur = hl.end_s - hl.start_s
        safe = "".join(c if c.isalnum() else "_" for c in (champ or "game"))
        out = out_dir / f"{g.match_id}_{safe}_{int(dur)}s.mp4"
        print(f"rendering {out.name} ({hl.start_s:.0f}s + {dur:.0f}s) ...")

        track_keyframes = None
        if track_on:
            info = ffprobe_media(cfg.ffprobe_path(), vod)
            src_w, src_h = int(info["width"]), int(info["height"])
            panel_w, panel_h = [int(x) for x in cfg.layout.gameplay_panel]
            clarity = bool(cfg.layout.clarity_zoom)
            _, _, cw, ch = compute_game_crop(src_w, src_h, panel_w, panel_h, clarity)
            from core.track import motion_centroid_samples, smooth_motion_keyframes
            from core.riot_client import kill_events
            game_start_s = float(hl.game_time_start_s)
            action_times = []
            try:
                for ev in kill_events(timeline):
                    t_clip = float(ev.get("timestamp", 0)) / 1000.0 - game_start_s
                    if -5.0 <= t_clip <= dur + 5.0:
                        action_times.append(t_clip)
            except Exception:
                action_times = []
            tr = getattr(cfg, "tracking", None)
            mode = str(getattr(tr, "mode", "smart")) if tr else "smart"
            samples = motion_centroid_samples(cfg.ffmpeg_path(), vod, hl.start_s, dur,
                                              src_w, src_h, cw, ch, sample_fps=1.0,
                                              action_times=action_times, mode=mode,
                                              max_offset_x=float(getattr(tr, "max_offset_x", 140)),
                                              max_offset_y=float(getattr(tr, "max_offset_y", 60)),
                                              deadzone_x=float(getattr(tr, "deadzone_x", 28)),
                                              deadzone_y=float(getattr(tr, "deadzone_y", 18)),
                                              action_window_s=float(getattr(tr, "action_window_s", 6.0)))
            if samples:
                track_keyframes = smooth_motion_keyframes(samples, 0.0, float(dur), step=0.5)
                print(f"  tracking: {len(track_keyframes)} keyframes (motion centroid, {len(samples)} samples, mode={mode}, actions={len(action_times)})")
            else:
                print("  tracking: no motion samples, falling back to static crop")

        ass_path = None
        if not args.no_captions and getattr(cfg.captions, "enabled", True):
            try:
                from core.caption_engine import make_captions
                print("  transcribing for captions (first run downloads the model to D:) ...")
                ass_path = make_captions(
                    cfg, vod, hl.start_s, dur,
                    out_path=Path(cfg.paths.work_dir) / f"captions_{g.match_id}.ass",
                )
                if ass_path is None:
                    print("  captions: no speech detected in this window (skipping)")
                else:
                    print(f"  captions -> {ass_path}")
            except Exception as exc:  # noqa: BLE001
                print(f"  WARN captions skipped: {exc}")
                ass_path = None

        render_short(cfg, vod, hl.start_s, dur, out,
                     ass_path=ass_path, hook_text=_hook_text(champ, hl),
                     track_keyframes=track_keyframes,
                     facecam_box=getattr(args, 'facecam_box', None))
        print(f"  wrote {out}")
    return 0


def cmd_render(args) -> int:
    cfg = load_config()
    if getattr(args, "encoder", None):
        cfg.ffmpeg.encoder = args.encoder
    args.facecam_box = _parse_facecam(getattr(args, 'facecam', None))
    youtube = args.youtube or _infer_youtube_id(args.vod)
    if not youtube:
        print("WARN: no YouTube anchor provided/inferred; alignment may fail.")
    rc = _render_one(cfg, args.vod, youtube, args)
    if rc == 0:
        print("DONE")
    return rc

def cmd_batch(args) -> int:
    cfg = load_config()
    if getattr(args, "encoder", None):
        cfg.ffmpeg.encoder = args.encoder
    args.facecam_box = _parse_facecam(getattr(args, 'facecam', None))
    root = Path(args.vod)
    if root.is_dir():
        vods = sorted(root.glob("*.mp4"))
    else:
        vods = [root] if root.exists() else sorted(root.parent.glob(root.name))
    if not vods:
        print(f"No VODs found for: {root}")
        return 1
    print(f"batch: {len(vods)} VOD(s)")
    failures = 0
    for vod in vods:
        youtube = getattr(args, "youtube", None) or _infer_youtube_id(vod)
        print(f"\n=== {vod.name} (youtube={youtube or 'none'}) ===")
        if not youtube:
            print("  WARN no YouTube anchor; skipping (pass --youtube or use [id] in filename)")
            failures += 1
            continue
        try:
            rc = _render_one(cfg, str(vod), youtube, args)
            if rc != 0:
                failures += 1
        except Exception as exc:  # noqa: BLE001
            print(f"  ERROR: {exc}")
            failures += 1
    print(f"BATCH DONE ({len(vods)-failures}/{len(vods)} ok)")
    return 1 if failures else 0

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="lol-shorts", description="LoL VOD -> vertical Shorts")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_common(sp):
        sp.add_argument("vod", help="Path to VOD mp4")
        sp.add_argument("youtube", nargs="?", default=None, help="YouTube URL/ID for stream-start anchor")

    pa = sub.add_parser("align", help="Align Riot games to VOD timeline")
    add_common(pa)
    pa.set_defaults(func=cmd_align)

    pc = sub.add_parser("curate", help="Rank highlight candidates")
    add_common(pc)
    pc.add_argument("--window", type=float, default=45.0)
    pc.add_argument("--top", type=int, default=10)
    pc.add_argument("--ai-score", action="store_true", help="Optional model scoring (local Ollama); falls back to deterministic")
    pc.set_defaults(func=cmd_curate)

    pr = sub.add_parser("render", help="Align + pick + render Short(s)")
    add_common(pr)
    pr.add_argument("--window", type=float, default=45.0)
    pr.add_argument("--all", action="store_true", help="Render every aligned game")
    pr.add_argument("--top", type=int, default=1, help="Render top N ranked picks (default 1)")
    pr.add_argument("--out-dir", default=None)
    pr.add_argument("--no-captions", action="store_true")
    pr.add_argument("--tracking", action="store_true")
    pr.add_argument("--no-tracking", action="store_true")
    pr.add_argument("--encoder", default=None, help="Override video encoder (e.g. libx264, h264_amf)")
    pr.add_argument("--facecam", default=None, help="Facecam box x,y,w,h in source pixels")
    pr.set_defaults(func=cmd_render)

    pb = sub.add_parser("batch", help="Render top highlight(s) for each VOD in a folder")
    pb.add_argument("vod", help="Folder containing .mp4 VODs (or a single mp4 path)")
    pb.add_argument("youtube", nargs="?", default=None, help="Optional YouTube ID/URL override (otherwise inferred from [id] in filename)")
    pb.add_argument("--window", type=float, default=45.0)
    pb.add_argument("--all", action="store_true")
    pb.add_argument("--top", type=int, default=1)
    pb.add_argument("--out-dir", default=None)
    pb.add_argument("--no-captions", action="store_true")
    pb.add_argument("--tracking", action="store_true")
    pb.add_argument("--no-tracking", action="store_true")
    pb.add_argument("--encoder", default=None, help="Override video encoder (e.g. libx264, h264_amf)")
    pb.add_argument("--facecam", default=None, help="Facecam box x,y,w,h in source pixels")
    pb.set_defaults(func=cmd_batch)

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
