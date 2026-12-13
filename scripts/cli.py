"""One-command CLI for LoL Auto-Shorts (M6, M4.5 render-path rewrite).

Usage:
  python scripts/cli.py align  <vod> <youtube>
  python scripts/cli.py curate <vod> <youtube> [--window 45] [--top 5]
  python scripts/cli.py render <vod> <youtube> [--window 45] [--all] [--top 1]
                                                [--no-captions] [--tracking|--no-tracking]
                                                [--compilation] [--compilation-mode best-of|concat]

v2 change: render now pulls MULTIPLE highlights per game (core.highlights.
find_highlights -- spree/multikill-aware) instead of exactly one, flattens
them across all aligned games, then ranks/selects --top N (or --all) from
that flattened pool. Previously "--top 5" could never return more than
len(games) clips even if a single game had several great moments; now a
single game's quadra kill AND legendary streak can both make the cut.

v3 change: --compilation now defaults to "best-of" mode -- instead of simply
stitching together the --top N full-length rendered clips, it independently
selects the best-ranked highlights across the WHOLE VOD (not limited by
--top), trims each one down to a short peak-centered window (not the full
pre-roll+payoff render window), and fits them into a target total duration
(--compilation-duration, default 50s) with a clip-count range
(--compilation-min-clips/--compilation-max-clips) and a per-clip length range
(--compilation-clip-min-s/--compilation-clip-max-s). When the target doesn't
divide evenly across an allowed clip count, the picker adds or drops a clip
rather than squeezing/stretching clip length past its clamp (ties prefer more,
shorter clips). The old behaviour -- concatenate the already-rendered --top N
clips as-is, full length -- is still available via --compilation-mode concat.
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
from core.highlights import find_highlights
from core.render import clip_output_path, compute_game_crop, render_short, vod_output_dir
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
        archive_dir=Path(cfg.paths.cache_dir) / "riot" / "archive",
        account_puuid=getattr(cfg.riot, "streamer_puuid", None),
    )


def _hook_text(champ: str | None, hl) -> str:
    # Prefer the real classified label (Quadra Kill, Legendary, Shutdown, ...)
    # when core.highlights identified one; falls back to the old heuristics
    # for callers still passing a plain pick_highlight() result.
    label = getattr(hl, "best_label", "") or ""
    if label and label.lower() != "kill":
        return label.upper()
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


def _align_kwargs(args) -> dict:
    """Common alignment options shared by align/curate/render/batch."""
    starts: dict[str, float] = {}
    for raw in getattr(args, "game_start", None) or []:
        mid, _, value = str(raw).partition("=")
        if mid and value:
            try:
                starts[mid.strip()] = float(value)
            except ValueError:
                print(f"  WARN ignoring --game-start {raw!r} (expected MATCH_ID=VOD_SECONDS)")
    return {
        "clock_offset_s": getattr(args, "clock_offset", None),
        "extra_match_ids": getattr(args, "match_id", None),
        "vod_start_overrides": starts or None,
    }


def cmd_align(args) -> int:
    cfg = load_config()
    mm = align_vod(cfg, args.vod, args.youtube, **_align_kwargs(args))
    for g in mm.games:
        status = "inside" if g.inside_vod else "OUTSIDE"
        print(
            f"  {g.match_id} {g.champion!s:<10} q={g.queue_id} "
            f"vod={g.vod_start_s:>7.1f}-{g.vod_end_s:<7.1f}s {status} conf={g.confidence}"
        )
    print(f"anchor={mm.anchor_utc} src={mm.anchor_source} clock_offset={mm.clock_offset_s:+.1f}s "
          f"needs_review={mm.needs_review} trim_start={mm.trimmed_start} trim_end={mm.trimmed_end}")
    out = save_match_map(cfg, mm)
    print(f"wrote {out}")
    return 0 if mm.games else 1


def cmd_curate(args) -> int:
    cfg = load_config()
    mm = align_vod(cfg, args.vod, args.youtube, **_align_kwargs(args))
    games = [g for g in mm.games if g.inside_vod]
    if not games:
        print("No fully-inside games to curate.")
        return 1
    riot = _riot(cfg)
    puuid = cfg.riot.streamer_puuid
    clips = curate_vod(cfg, args.vod, games, riot, puuid, window_s=args.window,
                       ai_score=bool(getattr(args, "ai_score", False)),
                       max_per_game=getattr(args, "max_per_game", 4))
    out = save_ranked(cfg, clips)
    for i, c in enumerate(clips[: args.top], 1):
        label = f" [{c.best_label}]" if c.best_label and c.best_label.lower() != "kill" else ""
        review = " NEEDS_REVIEW" if c.notes else ""
        print(f"  {i}. score={c.score:>6}{label} {c.match_id} {c.champion!s:<9} "
              f"kills={c.kills_in_window} my={c.my_kills_in_window} multi={c.multikill} "
              f"vod={c.start_s:.0f}-{c.end_s:.0f}s reasons={c.reasons}{review}")
    print(f"wrote {out}")
    return 0


def _render_one(cfg, vod: str, youtube: str | None, args) -> int:
    mm = align_vod(cfg, vod, youtube, **_align_kwargs(args))
    games = [g for g in mm.games if g.inside_vod]
    if not games:
        print(f"  No fully-inside games to render for {vod}.")
        return 1

    base_out = Path(args.out_dir or cfg.paths.output_shorts)
    vod_dir = vod_output_dir(base_out, vod)
    match_no = {id(g): i + 1 for i, g in enumerate(games)}
    riot = _riot(cfg)
    puuid = cfg.riot.streamer_puuid
    max_per_game = getattr(args, "max_per_game", 4)

    # Flatten ALL highlights across ALL games first, THEN rank/select top N.
    # (Previously: one pick_highlight() call per game, so --top N could never
    # exceed len(games) even when a single game had several great moments.)
    picks = []
    for g in games:
        match = riot.match(g.match_id)
        timeline = riot.timeline(g.match_id)
        champ = (participant(match, puuid) or {}).get("championName")
        game_highlights = find_highlights(
            match, timeline, puuid, g.vod_start_s, g.vod_end_s,
            window_s=args.window, max_per_game=max_per_game,
        )
        for hl in game_highlights:
            picks.append((g, hl, champ, match, timeline))
            label = f" [{hl.best_label}]" if hl.best_label and hl.best_label.lower() != "kill" else ""
            review = " NEEDS_REVIEW:" + ";".join(hl.notes) if hl.notes else ""
            print(f"  {g.match_id} {champ!s:<9} q={g.queue_id}{label} "
                  f"kills={hl.kills}/{hl.kills_total_game} my={hl.my_kills_in_window} "
                  f"multi={hl.multikill} vod={hl.start_s:.0f}-{hl.end_s:.0f}s peak={hl.peak_s:.0f}s"
                  f" value={hl.value:.1f}{review}")

    if not picks:
        print("  No highlight picks found.")
        return 1

    # Rank the flattened pool by value (falls back to old tie-breakers), then
    # select top N across the WHOLE VOD, or every pick with --all. This sorted
    # `picks` pool (full, un-sliced) is also what --compilation best-of mode
    # draws from, so a compilation isn't limited by --top.
    picks.sort(key=lambda x: (x[1].value, x[1].multikill, x[1].my_kills_in_window, x[1].kills), reverse=True)
    selected = picks if args.all else picks[: max(1, args.top)]

    track_on = bool(getattr(cfg, "tracking", None) and cfg.tracking.enabled)
    if args.tracking:
        track_on = True
    if args.no_tracking:
        track_on = False

    crop_mode = getattr(args, "crop_mode", None)
    compilation_only = bool(getattr(args, "compilation_only", False))
    compilation_requested = bool(getattr(args, "compilation", False)) or compilation_only
    compilation_mode = getattr(args, "compilation_mode", "best-of")
    if compilation_only and compilation_mode == "concat":
        print("  ERROR: --compilation-only requires --compilation-mode best-of (concat needs rendered clips).")
        return 1

    rendered: list[Path] = []
    if not compilation_only:
        for g, hl, champ, match, timeline in selected:
            dur = hl.end_s - hl.start_s
            out = clip_output_path(
                base_out, vod, match_no.get(id(g), 0),
                g.match_id, champ, hl.best_label, dur,
                start_s=hl.start_s,
            )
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
                        out_path=Path(cfg.paths.work_dir) / f"captions_{g.match_id}_{int(hl.start_s)}.ass",
                    )
                    if ass_path is None:
                        print("  captions: no speech detected in this window (skipping)")
                    else:
                        print(f"  captions -> {ass_path}")
                except Exception as exc:  # noqa: BLE001
                    print(f"  WARN captions skipped: {exc}")
                    ass_path = None

            if hl.notes:
                print(f"  NOTE: {'; '.join(hl.notes)}")

            render_short(cfg, vod, hl.start_s, dur, out,
                         ass_path=ass_path, hook_text=_hook_text(champ, hl),
                         track_keyframes=track_keyframes,
                         crop_mode=crop_mode,
                         facecam_box=getattr(args, 'facecam_box', None))
            print(f"  wrote {out}")
            rendered.append(out)
    else:
        print("  compilation-only: skipping individual clip renders")

    if compilation_requested:
        mode = compilation_mode
        name = getattr(args, "compilation_name", None) or "compilation"
        comp = vod_dir / f"{name}.mp4"
        if mode == "concat":
            if len(rendered) < 2:
                print("  compilation: need at least 2 clips, skipped")
            else:
                from core.compile import concat_videos
                print(f"compiling {len(rendered)} clips -> {comp.name} ...")
                concat_videos(cfg, rendered, comp, reencode=True)
                print(f"  wrote {comp}")
        else:
            # best-of: independently select + trim top-ranked highlights across
            # the whole VOD to fit a target total duration. Draws from the FULL
            # ranked `picks` pool (not just `selected`/--top), and skips
            # captions/tracking for speed.
            from core.compile import build_best_of_compilation
            ranked_hls = [hl for (_g, hl, _champ, _match, _tl) in picks]
            try:
                out, chosen = build_best_of_compilation(
                    cfg, vod, ranked_hls, comp,
                    target_s=getattr(args, "compilation_duration", 50.0),
                    min_clips=getattr(args, "compilation_min_clips", 3),
                    max_clips=getattr(args, "compilation_max_clips", 10),
                    clip_min_s=getattr(args, "compilation_clip_min_s", 4.0),
                    clip_max_s=getattr(args, "compilation_clip_max_s", 12.0),
                )
            except ValueError as exc:
                print(f"  compilation: {exc}")
            else:
                total = sum(p.duration_s for p in chosen)
                print(f"compiling {len(chosen)} clip(s), ~{total:.1f}s total -> {comp.name}")
                for p in chosen:
                    label = getattr(p.source, "best_label", "") or ""
                    tag = f" [{label}]" if label and label.lower() != "kill" else ""
                    print(f"  {p.source.match_id}{tag} peak={p.peak_s:.1f}s "
                          f"window={p.start_s:.1f}-{p.end_s:.1f}s ({p.duration_s:.1f}s)")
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

    def add_alignment(sp):
        sp.add_argument(
            "--clock-offset", type=float, default=None,
            help="Seconds between Riot gameStartTimestamp and in-game 0:00 "
                 "(default: config riot.clock_offset_s, ~11s)",
        )
        sp.add_argument(
            "--match-id", action="append", default=[],
            help="Extra match id to align even if Riot's by-puuid list omits it (repeatable)",
        )
        sp.add_argument(
            "--game-start", action="append", default=[],
            help="MATCH_ID=VOD_SECONDS where that game's in-game 0:00 appears in the VOD "
                 "(for client-only matches with no Riot start time; repeatable)",
        )

    def add_compilation(sp):
        sp.add_argument("--compilation", action="store_true",
                        help="Build a compilation from rendered/ranked clips")
        sp.add_argument("--compilation-only", action="store_true",
                        help="Build ONLY the compilation (skip rendering individual clips). "
                             "Implies --compilation and requires --compilation-mode best-of.")
        sp.add_argument("--compilation-name", default=None,
                        help="Output name for --compilation (default: compilation)")
        sp.add_argument("--compilation-mode", choices=["concat", "best-of"], default="best-of",
                        help="concat = stitch the --top N full-length rendered clips as-is; "
                             "best-of = independently pick top-ranked highlights across the whole "
                             "VOD and trim each to a short peak window to fit "
                             "--compilation-duration (default: best-of)")
        sp.add_argument("--compilation-duration", type=float, default=50.0,
                        help="Target total compilation length in seconds, best-of mode (default 50)")
        sp.add_argument("--compilation-min-clips", type=int, default=3,
                        help="Minimum number of clips in a best-of compilation (default 3)")
        sp.add_argument("--compilation-max-clips", type=int, default=10,
                        help="Maximum number of clips in a best-of compilation (default 10)")
        sp.add_argument("--compilation-clip-min-s", type=float, default=4.0,
                        help="Minimum length per clip in a best-of compilation, seconds (default 4)")
        sp.add_argument("--compilation-clip-max-s", type=float, default=12.0,
                        help="Maximum length per clip in a best-of compilation, seconds (default 12)")

    pa = sub.add_parser("align", help="Align Riot games to VOD timeline")
    add_common(pa)
    add_alignment(pa)
    pa.set_defaults(func=cmd_align)

    pc = sub.add_parser("curate", help="Rank highlight candidates")
    add_common(pc)
    add_alignment(pc)
    pc.add_argument("--window", type=float, default=45.0)
    pc.add_argument("--top", type=int, default=10)
    pc.add_argument("--max-per-game", type=int, choices=range(1, 6), default=3,
                    help="Max non-overlapping highlights per game (1-5, default 3)")
    pc.add_argument("--ai-score", action="store_true", help="Optional model scoring (local Ollama); falls back to deterministic")
    pc.set_defaults(func=cmd_curate)

    pr = sub.add_parser("render", help="Align + pick + render Short(s)")
    add_common(pr)
    add_alignment(pr)
    pr.add_argument("--window", type=float, default=45.0)
    pr.add_argument("--all", action="store_true", help="Render every highlight found (across all games)")
    pr.add_argument("--top", type=int, default=1, help="Render top N ranked picks across the whole VOD (default 1)")
    pr.add_argument("--max-per-game", type=int, choices=range(1, 6), default=3,
                    help="Max non-overlapping highlights per game before ranking (1-5, default 3)")
    pr.add_argument("--out-dir", default=None)
    pr.add_argument("--no-captions", action="store_true")
    pr.add_argument("--tracking", action="store_true")
    pr.add_argument("--no-tracking", action="store_true")
    pr.add_argument("--crop-mode", choices=["center", "medium", "wide"], default=None,
                    help="Gameplay crop width (default: config layout.crop_mode)")
    add_compilation(pr)
    pr.add_argument("--encoder", default=None, help="Override video encoder (e.g. libx264, h264_amf)")
    pr.add_argument("--facecam", default=None, help="Facecam box x,y,w,h in source pixels")
    pr.set_defaults(func=cmd_render)

    pb = sub.add_parser("batch", help="Render top highlight(s) for each VOD in a folder")
    pb.add_argument("vod", help="Folder containing .mp4 VODs (or a single mp4 path)")
    pb.add_argument("youtube", nargs="?", default=None, help="Optional YouTube ID/URL override (otherwise inferred from [id] in filename)")
    add_alignment(pb)
    pb.add_argument("--window", type=float, default=45.0)
    pb.add_argument("--all", action="store_true")
    pb.add_argument("--top", type=int, default=1)
    pb.add_argument("--max-per-game", type=int, choices=range(1, 6), default=3)
    pb.add_argument("--out-dir", default=None)
    pb.add_argument("--no-captions", action="store_true")
    pb.add_argument("--tracking", action="store_true")
    pb.add_argument("--no-tracking", action="store_true")
    pb.add_argument("--crop-mode", choices=["center", "medium", "wide"], default=None,
                    help="Gameplay crop width (default: config layout.crop_mode)")
    add_compilation(pb)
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