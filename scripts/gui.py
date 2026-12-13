"""Gradio review/render UI for LoL Auto-Shorts (M6, M4.5 rewrite).

Runs locally. Temp/cache redirected to D: via config_loader.apply_env().

v2 change: the ranked table and render path both use the multi-highlight,
spree/multikill-aware curator/selector (core.curate.curate_vod /
core.highlights.find_highlights) instead of one pick per game, and surface
best_label / notes so a reviewer can see WHY a clip ranked where it did and
whether its payoff/lead-in was clamped before committing to a render.

v3 change: compilation now defaults to "best-of" -- instead of just stitching
the Render-top-N clips together, it independently picks the best-ranked
highlights across the whole VOD, trims each down to a short peak-centered
window, and fits them into a target total length (with clip-count and
per-clip-length ranges). The old "stitch whatever was rendered, full length"
behaviour is kept as the alternate compilation mode.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.align import align_vod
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


def analyze(vod_path: str, youtube: str, window_s: float, max_per_game: int = 3):
    cfg = load_config()
    if not vod_path or not Path(vod_path).exists():
        return [], "VOD path not found.", None
    mm = align_vod(cfg, vod_path, youtube or None)
    games = [g for g in mm.games if g.inside_vod]
    if not games:
        return [], f"No fully-inside games. needs_review={mm.needs_review} anchor={mm.anchor_utc}", None
    riot = _riot(cfg)
    puuid = cfg.riot.streamer_puuid
    clips = curate_vod(cfg, vod_path, games, riot, puuid, window_s=float(window_s),
                       max_per_game=int(max_per_game))
    save_ranked(cfg, clips)
    rows = []
    for i, c in enumerate(clips, 1):
        label = c.best_label or ("Kill" if c.my_kills_in_window else "")
        review = "; ".join(c.notes) if c.notes else ""
        rows.append([i, round(c.score, 2), label, c.match_id, c.champion, c.kills_in_window,
                     c.my_kills_in_window, c.multikill, round(c.start_s, 1), round(c.end_s, 1),
                     round(c.duration_s, 1), review])
    status = (f"anchor={mm.anchor_utc} ({mm.anchor_source}) | offset={mm.clock_offset_s:+.1f}s "
              f"| games={len(games)} | ranked={len(clips)} | needs_review={mm.needs_review}")
    if mm.coverage_warnings:
        status += " | " + " / ".join(mm.coverage_warnings)
    return rows, status, clips


_state = {"clips": None, "vod": None, "youtube": None, "window": 45.0}


def ui_analyze(vod_path, youtube, window_s, max_per_game):
    rows, status, clips = analyze(vod_path, youtube, window_s, max_per_game)
    _state.update({"clips": clips, "vod": vod_path, "youtube": youtube, "window": float(window_s)})
    return rows, status


def ui_render(vod_path, youtube, window_s, top_n, tracking_mode, no_captions, max_per_game,
              crop_mode, compilation, compilation_only, compilation_mode, compilation_duration,
              compilation_min_clips, compilation_max_clips, compilation_name):
    cfg = load_config()
    vod = vod_path or _state.get("vod")
    yt = youtube or _state.get("youtube")
    window = float(window_s or _state.get("window") or 45.0)
    if not vod or not Path(vod).exists():
        return "VOD path not found."

    mm = align_vod(cfg, vod, yt or None)
    games = [g for g in mm.games if g.inside_vod]
    if not games:
        return f"No fully-inside games. needs_review={mm.needs_review}"

    riot = _riot(cfg)
    puuid = cfg.riot.streamer_puuid

    # Flatten ALL highlights across ALL games first, THEN rank/select top N.
    picks = []
    for g in games:
        match = riot.match(g.match_id)
        timeline = riot.timeline(g.match_id)
        champ = (participant(match, puuid) or {}).get("championName")
        game_highlights = find_highlights(
            match, timeline, puuid, g.vod_start_s, g.vod_end_s,
            window_s=window, max_per_game=int(max_per_game),
        )
        for hl in game_highlights:
            picks.append((g, hl, champ, match, timeline))

    if not picks:
        return "No highlight picks found."

    picks.sort(key=lambda x: (x[1].value, x[1].multikill, x[1].my_kills_in_window, x[1].kills), reverse=True)
    top_picks = picks[: max(1, int(top_n))]

    track_on = bool(getattr(cfg, "tracking", None) and cfg.tracking.enabled)
    if tracking_mode == "Force on":
        track_on = True
    elif tracking_mode == "Force off":
        track_on = False

    base_out = Path(cfg.paths.output_shorts)
    vod_dir = vod_output_dir(base_out, vod)
    match_no = {id(g): i + 1 for i, g in enumerate(games)}
    logs = []
    rendered = []
    compilation_requested = bool(compilation) or bool(compilation_only)
    is_stitch = compilation_mode == "Stitch rendered clips"
    if compilation_only and is_stitch:
        return "Compilation only requires Best-of mode (Stitch needs rendered clips)."

    if not compilation_only:
        for g, hl, champ, match, timeline in top_picks:
            dur = hl.end_s - hl.start_s
            out = clip_output_path(
                base_out, vod, match_no.get(id(g), 0),
                g.match_id, champ, hl.best_label, dur,
                start_s=hl.start_s,
            )
            label_tag = f" [{hl.best_label}]" if hl.best_label and hl.best_label.lower() != "kill" else ""
            logs.append(f"Rendering {out.name}{label_tag} ({hl.start_s:.0f}s + {dur:.0f}s) ...")
            if hl.notes:
                logs.append(f"  NOTE: {'; '.join(hl.notes)}")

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
                    logs.append(f"  tracking: {len(track_keyframes)} keyframes ({len(samples)} samples, mode={mode}, actions={len(action_times)})")
                else:
                    logs.append("  tracking: no motion samples, static fallback")

            ass_path = None
            if not no_captions and getattr(cfg.captions, "enabled", True):
                try:
                    from core.caption_engine import make_captions
                    ass_path = make_captions(cfg, vod, hl.start_s, dur,
                                             out_path=Path(cfg.paths.work_dir) / f"captions_{g.match_id}_{int(hl.start_s)}.ass")
                    logs.append("  captions: " + ("ok" if ass_path else "no speech (skipped)"))
                except Exception as exc:  # noqa: BLE001
                    logs.append(f"  captions skipped: {exc}")
                    ass_path = None

            render_short(cfg, vod, hl.start_s, dur, out, ass_path=ass_path,
                         hook_text=_hook_text(champ, hl), track_keyframes=track_keyframes,
                         crop_mode=crop_mode)
            logs.append(f"  wrote {out}")
            rendered.append(out)
    else:
        logs.append("Compilation only: skipping individual clip renders.")

    if compilation_requested:
        name = "".join(c for c in (compilation_name or "compilation") if c.isalnum() or c in "_- ").strip() or "compilation"
        comp = vod_dir / f"{name}.mp4"
        if is_stitch:
            if len(rendered) < 2:
                logs.append("compilation: need at least 2 clips, skipped")
            else:
                from core.compile import concat_videos
                logs.append(f"compiling {len(rendered)} clips -> {comp.name} ...")
                concat_videos(cfg, rendered, comp, reencode=True)
                logs.append(f"  wrote {comp}")
        else:
            # Best-of: independently select + trim top-ranked highlights across
            # the WHOLE VOD (the full sorted `picks` pool, not just top_picks)
            # to fit a target total duration. Skips captions/tracking.
            from core.compile import build_best_of_compilation
            ranked_hls = [hl for (_g, hl, _champ, _match, _tl) in picks]
            try:
                out, chosen = build_best_of_compilation(
                    cfg, vod, ranked_hls, comp,
                    target_s=float(compilation_duration),
                    min_clips=int(compilation_min_clips),
                    max_clips=int(compilation_max_clips),
                )
            except ValueError as exc:
                logs.append(f"compilation: {exc}")
            else:
                total = sum(p.duration_s for p in chosen)
                logs.append(f"best-of compilation: {len(chosen)} clip(s), ~{total:.1f}s -> {comp.name}")
                for p in chosen:
                    label = getattr(p.source, "best_label", "") or ""
                    tag = f" [{label}]" if label and label.lower() != "kill" else ""
                    logs.append(f"  {p.source.match_id}{tag} peak={p.peak_s:.1f}s ({p.duration_s:.1f}s)")
                logs.append(f"  wrote {out}")

    logs.append("DONE")
    return "\n".join(logs)


def build_ui():
    import gradio as gr
    cfg = load_config()
    default_vod = ""
    vod_dir = Path(cfg.paths.input_vods)
    if vod_dir.exists():
        mp4s = sorted(vod_dir.glob("*.mp4"))
        if mp4s:
            default_vod = str(mp4s[0])

    with gr.Blocks(title="LoL Auto-Shorts") as demo:
        gr.Markdown("# LoL Auto-Shorts\nAlign a VOD to Riot matches, rank highlights (incl. sprees/multikills), render vertical Shorts. Temp/cache on D:.")
        with gr.Row():
            vod = gr.Textbox(
                label="VOD path (mp4)", value=default_vod, scale=3,
                info="Local path to the downloaded VOD mp4 (e.g. E:\\LoL-VODs\\League of Legends - Day 2 [ID].mp4).",
            )
            youtube = gr.Textbox(
                label="YouTube URL/ID (stream anchor)", scale=2,
                info="YouTube URL or 11-char ID. Used as the stream-start anchor so in-game time maps to the VOD.",
            )
        with gr.Row():
            window = gr.Slider(
                20, 65, value=45, step=5, label="Clip window (s)",
                info="Length of each rendered clip (seconds).",
            )
            top_n = gr.Slider(
                1, 10, value=1, step=1, label="Render top N (across all games)",
                info="How many of the highest-scoring clips to render overall (whole VOD), not per game.",
            )
            max_per_game = gr.Slider(
                1, 5, value=3, step=1, label="Max highlights per game (1-5)",
                info="How many candidate moments to consider per match before ranking.",
            )
            tracking = gr.Radio(
                ["Config default", "Force on", "Force off"], value="Config default", label="Tracking",
                info="Action-follow camera pan. 'Force off' = static crop (safest). 'Config default' uses config.yaml.",
            )
            no_caps = gr.Checkbox(
                label="No captions", value=False,
                info="Skip captions for faster renders.",
            )
        with gr.Row():
            crop_mode = gr.Dropdown(
                ["center", "medium", "wide"],
                value=getattr(getattr(cfg, "layout", None), "crop_mode", "center") or "center",
                label="Crop mode",
                info="center = tight; medium = wider; wide = 1080x1080 panel (widest view, best for long-range champs).",
            )
        with gr.Row():
            compilation = gr.Checkbox(
                label="Build compilation", value=False,
                info="Build a merged best-of MP4 in the VOD's output folder.",
            )
            compilation_only = gr.Checkbox(
                label="Compilation only", value=False,
                info="Skip saving individual clips; output only the best-of compilation (implies Build compilation).",
            )
            compilation_mode = gr.Radio(
                ["Best-of (trimmed to fit)", "Stitch rendered clips"],
                value="Best-of (trimmed to fit)",
                label="Compilation mode",
                info="Best-of = auto-pick top highlights across the whole VOD (independent of 'Render top N'), "
                     "trim each to its peak moment, and fit the target length below. "
                     "Stitch = concatenate the 'Render top N' clips as rendered, full length, no trimming.",
            )
            compilation_name = gr.Textbox(
                label="Compilation name", value="compilation", scale=2,
                info="Filename (no extension) for the merged compilation.",
            )
        with gr.Row():
            compilation_duration = gr.Slider(
                20, 120, value=50, step=5, label="Compilation target length (s)",
                info="Best-of mode only: desired total length of the compilation.",
            )
            compilation_min_clips = gr.Slider(
                1, 10, value=3, step=1, label="Min clips in compilation",
                info="Best-of mode only. If the target can't be hit within min/max, a clip is "
                     "added or dropped rather than stretching/squeezing clip lengths.",
            )
            compilation_max_clips = gr.Slider(
                1, 20, value=10, step=1, label="Max clips in compilation",
                info="Best-of mode only.",
            )
        with gr.Row():
            btn_analyze = gr.Button("Align & Rank", variant="secondary")
            btn_render = gr.Button("Render", variant="primary")
        gr.Markdown(
            "*Tip:* **Align & Rank** finds/ranks candidates only (no render). "
            "**Render** writes the selected top N clips to `E:\\LoL-Shorts\\<VOD>\\<match-no>_<match>_<champ>\\`, "
            "and, if Build compilation is checked, also writes `<VOD>\\<compilation name>.mp4`."
        )

        status = gr.Textbox(label="Status", interactive=False, info="Anchor/offset/games/ranked summary and warnings.")
        table = gr.Dataframe(
            headers=["#", "score", "label", "match_id", "champion", "kills", "my_kills",
                     "multikill", "start_s", "end_s", "dur_s", "notes"],
            label="Ranked candidates (sprees/multikills labeled; notes flag clamped payoff/lead-in)",
            interactive=False,
        )
        log = gr.Textbox(label="Render log", lines=10, interactive=False, info="Render progress and output file paths.")

        btn_analyze.click(ui_analyze, inputs=[vod, youtube, window, max_per_game], outputs=[table, status])
        btn_render.click(
            ui_render,
            inputs=[vod, youtube, window, top_n, tracking, no_caps, max_per_game,
                    crop_mode, compilation, compilation_only, compilation_mode, compilation_duration,
                    compilation_min_clips, compilation_max_clips, compilation_name],
            outputs=[log],
        )

    return demo


def main():
    # load_config() already applied env (TMP/GRADIO_TEMP_DIR -> D:)
    load_config()
    demo = build_ui()
    demo.queue().launch(server_name="127.0.0.1", server_port=7860, share=False)


if __name__ == "__main__":
    main()