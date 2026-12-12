"""End-to-end: align a VOD, pick the best highlight(s), render Short(s).

Usage:
  python scripts/make_short.py "<vod>" <youtube_url_or_id> [--all] [--window 45]

v2 change: pulls MULTIPLE highlights per game (core.highlights.find_highlights,
spree/multikill-aware) instead of exactly one, flattens across all games, and
ranks/selects from that flattened pool with --top/--all. A single game's
quadra kill AND a separate legendary streak can now both be rendered.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.align import align_vod
from core.config_loader import load_config
from core.ffmpeg_utils import ffprobe_media
from core.highlights import find_highlights
from core.render import compute_game_crop, render_short
from core.riot_client import RiotClient, participant


def _riot(cfg):
    key = os.environ.get(cfg.riot.api_key_env, "").strip()
    return RiotClient(
        key,
        cfg.riot.platform,
        cfg.riot.routing,
        account_routing=getattr(cfg.riot, "account_routing", None),
        cache_dir=Path(cfg.paths.cache_dir) / "riot",
    )


def _hook_text(champ: str | None, hl) -> str:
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("vod")
    ap.add_argument("youtube", nargs="?", default=None)
    ap.add_argument("--all", action="store_true", help="render every highlight found (across all games)")
    ap.add_argument("--window", type=float, default=45.0, help="clip length seconds")
    ap.add_argument("--top", type=int, default=1, help="render top N ranked picks across the whole VOD")
    ap.add_argument("--max-per-game", type=int, default=4, help="max non-overlapping highlights considered per game")
    ap.add_argument("--out-dir", default=None)
    ap.add_argument("--no-captions", action="store_true", help="skip burned-in captions")
    ap.add_argument("--tracking", action="store_true",
                    help="enable dynamic crop tracking (overrides config)")
    ap.add_argument("--no-tracking", action="store_true",
                    help="force static centred crop")
    args = ap.parse_args()

    cfg = load_config()
    mm = align_vod(cfg, args.vod, args.youtube)
    games = [g for g in mm.games if g.inside_vod]
    if not games:
        print("No fully-inside games to render.")
        return 1

    out_dir = Path(args.out_dir or cfg.paths.output_shorts)
    out_dir.mkdir(parents=True, exist_ok=True)
    riot = _riot(cfg)
    puuid = cfg.riot.streamer_puuid

    # Flatten ALL highlights across ALL games first, THEN rank/select.
    picks = []
    for g in games:
        match = riot.match(g.match_id)
        timeline = riot.timeline(g.match_id)
        champ = (participant(match, puuid) or {}).get("championName")
        game_highlights = find_highlights(
            match, timeline, puuid, g.vod_start_s, g.vod_end_s,
            window_s=args.window, max_per_game=args.max_per_game,
        )
        for hl in game_highlights:
            picks.append((g, hl, champ, match, timeline))
            label = f" [{hl.best_label}]" if hl.best_label and hl.best_label.lower() != "kill" else ""
            review = " NEEDS_REVIEW:" + ";".join(hl.notes) if hl.notes else ""
            print(
                f"  {g.match_id} {champ!s:<9} q={g.queue_id}{label} "
                f"kills={hl.kills}/{hl.kills_total_game} "
                f"my={hl.my_kills_in_window} multi={hl.multikill} "
                f"vod={hl.start_s:.0f}-{hl.end_s:.0f}s peak={hl.peak_s:.0f}s "
                f"value={hl.value:.1f}{review}"
            )

    if not picks:
        print("No highlight picks found.")
        return 1

    if not args.all:
        picks.sort(key=lambda x: (x[1].value, x[1].multikill, x[1].my_kills_in_window, x[1].kills), reverse=True)
        picks = picks[: max(1, args.top)]

    for g, hl, champ, match, timeline in picks:
        dur = hl.end_s - hl.start_s
        safe = "".join(c if c.isalnum() else "_" for c in (champ or "game"))
        label_slug = "".join(c if c.isalnum() else "" for c in (hl.best_label or "")) or None
        fname_parts = [g.match_id, safe]
        if label_slug and label_slug.lower() != "kill":
            fname_parts.append(label_slug)
        fname_parts.append(f"{int(dur)}s")
        out = out_dir / ("_".join(fname_parts) + ".mp4")
        print(f"rendering {out.name} ({hl.start_s:.0f}s + {dur:.0f}s) ...")

        # --- M5 dynamic tracking keyframes ---
        track_on = bool(getattr(cfg, "tracking", None) and cfg.tracking.enabled)
        if args.tracking:
            track_on = True
        if args.no_tracking:
            track_on = False

        track_keyframes = None
        if track_on:
            info = ffprobe_media(cfg.ffprobe_path(), args.vod)
            src_w, src_h = int(info["width"]), int(info["height"])
            panel_w, panel_h = [int(x) for x in cfg.layout.gameplay_panel]
            clarity = bool(cfg.layout.clarity_zoom)
            _, _, cw, ch = compute_game_crop(src_w, src_h, panel_w, panel_h, clarity)

            from core.track import motion_centroid_samples, smooth_motion_keyframes
            from core.riot_client import kill_events
            # action times (clip-relative): kills near this window
            game_start_s = float(hl.game_time_start_s)
            action_times = []
            try:
                for ev in kill_events(timeline):
                    t_game = float(ev.get("timestamp", 0)) / 1000.0
                    t_clip = t_game - game_start_s
                    if -5.0 <= t_clip <= dur + 5.0:
                        action_times.append(t_clip)
            except Exception:
                action_times = []

            tr = getattr(cfg, "tracking", None)
            mode = str(getattr(tr, "mode", "smart")) if tr else "smart"
            samples = motion_centroid_samples(
                cfg.ffmpeg_path(), args.vod, hl.start_s, dur,
                src_w, src_h, cw, ch, sample_fps=1.0,
                action_times=action_times,
                mode=mode,
                max_offset_x=float(getattr(tr, "max_offset_x", 140)),
                max_offset_y=float(getattr(tr, "max_offset_y", 60)),
                deadzone_x=float(getattr(tr, "deadzone_x", 28)),
                deadzone_y=float(getattr(tr, "deadzone_y", 18)),
                action_window_s=float(getattr(tr, "action_window_s", 6.0)),
            )
            if samples:
                track_keyframes = smooth_motion_keyframes(samples, 0.0, float(dur), step=0.5)
                print(f"  tracking: {len(track_keyframes)} keyframes "
                      f"(motion centroid, {len(samples)} samples, mode={mode}, actions={len(action_times)})")
            else:
                print("  tracking: no motion samples, falling back to static crop")
        # -------------------------------------

        ass_path = None
        if not args.no_captions and getattr(cfg.captions, "enabled", True):
            try:
                from core.caption_engine import make_captions

                print("  transcribing for captions (first run downloads the model to D:) ...")
                ass_path = make_captions(
                    cfg, args.vod, hl.start_s, dur,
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

        render_short(
            cfg,
            args.vod,
            hl.start_s,
            dur,
            out,
            ass_path=ass_path,
            hook_text=_hook_text(champ, hl),
            track_keyframes=track_keyframes,
        )
        print(f"  wrote {out}")

    print("DONE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())