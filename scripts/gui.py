"""Gradio review/render UI for LoL Auto-Shorts (M6).

Runs locally. Temp/cache redirected to D: via config_loader.apply_env().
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


def analyze(vod_path: str, youtube: str, window_s: float):
    cfg = load_config()
    if not vod_path or not Path(vod_path).exists():
        return [], "VOD path not found.", None
    mm = align_vod(cfg, vod_path, youtube or None)
    games = [g for g in mm.games if g.inside_vod]
    if not games:
        return [], f"No fully-inside games. needs_review={mm.needs_review} anchor={mm.anchor_utc}", None
    riot = _riot(cfg)
    puuid = cfg.riot.streamer_puuid
    clips = curate_vod(cfg, vod_path, games, riot, puuid, window_s=float(window_s))
    save_ranked(cfg, clips)
    rows = []
    for i, c in enumerate(clips, 1):
        rows.append([i, round(c.score, 2), c.match_id, c.champion, c.kills_in_window,
                     c.my_kills_in_window, c.multikill, round(c.start_s, 1), round(c.end_s, 1),
                     round(c.duration_s, 1)])
    status = (f"anchor={mm.anchor_utc} ({mm.anchor_source}) | games={len(games)} "
              f"| ranked={len(clips)} | needs_review={mm.needs_review}")
    return rows, status, clips


_state = {"clips": None, "vod": None, "youtube": None, "window": 45.0}


def ui_analyze(vod_path, youtube, window_s):
    rows, status, clips = analyze(vod_path, youtube, window_s)
    _state.update({"clips": clips, "vod": vod_path, "youtube": youtube, "window": float(window_s)})
    return rows, status


def ui_render(vod_path, youtube, window_s, top_n, tracking_mode, no_captions):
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
    picks = []
    for g in games:
        match = riot.match(g.match_id)
        timeline = riot.timeline(g.match_id)
        hl = pick_highlight(match, timeline, puuid, g.vod_start_s, g.vod_end_s, window_s=window)
        if hl is None:
            continue
        champ = (participant(match, puuid) or {}).get("championName")
        picks.append((g, hl, champ, match, timeline))

    picks.sort(key=lambda x: (x[1].multikill, x[1].my_kills_in_window, x[1].kills), reverse=True)
    picks = picks[: max(1, int(top_n))]

    track_on = bool(getattr(cfg, "tracking", None) and cfg.tracking.enabled)
    if tracking_mode == "Force on":
        track_on = True
    elif tracking_mode == "Force off":
        track_on = False

    out_dir = Path(cfg.paths.output_shorts)
    out_dir.mkdir(parents=True, exist_ok=True)
    logs = []
    for g, hl, champ, match, timeline in picks:
        dur = hl.end_s - hl.start_s
        safe = "".join(c if c.isalnum() else "_" for c in (champ or "game"))
        out = out_dir / f"{g.match_id}_{safe}_{int(dur)}s.mp4"
        logs.append(f"Rendering {out.name} ({hl.start_s:.0f}s + {dur:.0f}s) ...")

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
                                         out_path=Path(cfg.paths.work_dir) / f"captions_{g.match_id}.ass")
                logs.append("  captions: " + ("ok" if ass_path else "no speech (skipped)"))
            except Exception as exc:  # noqa: BLE001
                logs.append(f"  captions skipped: {exc}")
                ass_path = None

        render_short(cfg, vod, hl.start_s, dur, out, ass_path=ass_path,
                     hook_text=_hook_text(champ, hl), track_keyframes=track_keyframes)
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
        gr.Markdown("# LoL Auto-Shorts\nAlign a VOD to Riot matches, rank highlights, render vertical Shorts. Temp/cache on D:.")
        with gr.Row():
            vod = gr.Textbox(label="VOD path (mp4)", value=default_vod, scale=3)
            youtube = gr.Textbox(label="YouTube URL/ID (stream anchor)", scale=2)
        with gr.Row():
            window = gr.Slider(20, 60, value=45, step=5, label="Clip window (s)")
            top_n = gr.Slider(1, 5, value=1, step=1, label="Render top N")
            tracking = gr.Radio(["Config default", "Force on", "Force off"], value="Config default", label="Tracking")
            no_caps = gr.Checkbox(label="No captions", value=False)
        with gr.Row():
            btn_analyze = gr.Button("Align & Rank", variant="secondary")
            btn_render = gr.Button("Render", variant="primary")

        status = gr.Textbox(label="Status", interactive=False)
        table = gr.Dataframe(headers=["#", "score", "match_id", "champion", "kills", "my_kills", "multikill", "start_s", "end_s", "dur_s"],
                             label="Ranked candidates", interactive=False)
        log = gr.Textbox(label="Render log", lines=10, interactive=False)

        btn_analyze.click(ui_analyze, inputs=[vod, youtube, window], outputs=[table, status])
        btn_render.click(ui_render, inputs=[vod, youtube, window, top_n, tracking, no_caps], outputs=[log])

    return demo


def main():
    # load_config() already applied env (TMP/GRADIO_TEMP_DIR -> D:)
    load_config()
    demo = build_ui()
    demo.queue().launch(server_name="127.0.0.1", server_port=7860, share=False)


if __name__ == "__main__":
    main()
