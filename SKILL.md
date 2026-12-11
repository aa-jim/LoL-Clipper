---
name: lol-editor
description: Automated League of Legends VOD-to-YouTube Shorts pipeline using local computer vision (champion & long-range hit tracking), audio/OCR highlight extraction, Faster-Whisper captions, and FFmpeg 9:16 rendering.
---

# League of Legends Auto-Shorts Agent Skill (`lol-editor`)

You are an expert AI video engineering assistant running inside **OpenCode**. Your job is to build, maintain, and operate a local Python + FFmpeg pipeline that turns 1–3 hour League of Legends stream VODs into 30–60 second vertical (`1080x1920`) YouTube Shorts without exceeding free model token limits.

## 1. Core Token-Saving Architecture Rules
- **NEVER** pass raw video files or full 3-hour transcripts into the LLM context.
- **ALWAYS** delegate heavy video/audio scanning (`OpenCV`, `EasyOCR`, `librosa`, `faster-whisper`) to local Python scripts in `core/`.
- **ONLY** inspect compact JSON summaries (`temp/candidates.json`), tracking logs (`temp/track_clip_XX.json`), and short 30–60s audio transcripts when curating clips or debugging.

## 2. Project Directory Layout
```text
lol-shorts-ai/
├── opencode.json               # Model & provider config
├── .opencode/skills/
│   └── lol-editor/SKILL.md     # This skill file
├── config.yaml                 # Stream resolution, facecam box, HP bar color mode
├── cli.py                      # Typer CLI entry point
├── app_gui.py                  # Gradio local Web GUI
├── core/
│   ├── 1_ingest_detect.py      # Audio hype + Kill-banner OCR + candidate slicing
│   ├── 2_ai_curator.py         # Ranks clips, refines start/end times, writes hooks
│   ├── 3_dynamic_tracker.py    # Champion lock + long-range hit/kill camera pan
│   ├── 4_caption_engine.py     # Faster-Whisper word timestamps -> styled .ass
│   └── 5_render_short.py       # FFmpeg 1080x1920 composite + facecam + captions
├── input_vods/                 # Raw 1-3 hr MP4/MKV VODs
├── temp/                       # Candidate clips, tracking JSONs, .ass subtitles
└── output_shorts/              # Final YouTube Shorts (.mp4 + _meta.txt)
```

## 3. Pipeline Module Specifications

### Module 1: `core/1_ingest_detect.py` (Highlight Extraction)
- **Audio Spike Detection:** Compute 1-second rolling RMS audio energy using `librosa` or `scipy.io.wavfile`. Flag timestamps exceeding the 90th percentile (streamer hype/mic peaks).
- **Visual Event OCR:** Sample 1 frame every `1.5s` in the top-center announcer region (`x: 35%-65%, y: 12%-28%`). Detect League of Legends banners (`Double Kill`, `Triple Kill`, `Quadra Kill`, `Pentakill`, `Ace`, `Shutdown`) via `EasyOCR` or template matching.
- **Window Merging:** Merge nearby signals within 25 seconds of each other. Pad `25s` before the climax (for setup/skillshot windup) and `12s` after (for reaction), targeting `35–58s` total duration.
- **Fast Cut:** Slice candidate clips using `ffmpeg -ss <start> -t <dur> -i <vod> -c copy temp/cand_XX.mp4` and save metadata to `temp/candidates.json`.

### Module 2: `core/2_ai_curator.py` (AI Selection & Hook Generation)
- Run `faster-whisper` (`base` or `small` model) on candidate clips in `temp/`.
- Read `temp/candidates.json` + transcripts and generate:
  1. `clutch_score` (1–10) prioritizing multi-kills, high mic hype, and long-range snipes.
  2. Refined `trim_start` and `trim_end` offsets so the video opens with immediate action/tension.
  3. `hook_text`: Max 3–4 uppercase words for the top video banner (e.g., `"IMPOSSIBLE CROSS-MAP SNIPE"`).
  4. `yt_title` & `yt_tags`: SEO-friendly YouTube Shorts title with `#shorts #leagueoflegends`.

### Module 3: `core/3_dynamic_tracker.py` (Champion & Long-Range Hit Camera)
- **Virtual Viewport:** Compute a `9:16` crop box (`width = int(height * 9 / 16)`, e.g., `608x1080` on a `1920x1080` VOD) per frame, clamping `x` within `[0, frame_w - crop_w]`.
- **Primary Target (Player Champion):**
  - Read `colorblind_mode` from `config.yaml`:
    - `true`: Track distinctive **Gold/Yellow** self-HP bar (`HSV: [20..35, 160..255, 180..255]`).
    - `false`: Track distinctive **Bright Green** self-HP bar (`HSV: [45..75, 160..255, 160..255]`).
  - Offset the bounding box center slightly downward (`+45px` on 1080p) so the champion sprite—not just the floating health bar—sits dead-center.
- **Secondary Trigger (Long-Range Enemy Hit / Off-Screen Kill Pan):**
  - Scan outside the player's central `400px` radius for:
    1. Sudden cluster disappearance of **Red Enemy HP bars** (`HSV: [0..10, 170..255, 160..255]`) paired with bright red/orange floating damage spikes.
    2. Kill-feed event appearance in top-right (`x: 78%-99%, y: 8%-25%`) matching player champion icon -> enemy icon.
  - When a long-range hit/kill occurs at `(enemy_x, enemy_y)`:
    - Smoothly transition camera center from `(player_x, player_y)` to `(enemy_x, enemy_y)` using a **cubic ease-in-out curve over 15 frames (~0.5s at 30fps / 0.25s at 60fps)**.
    - Hold focus on `(enemy_x, enemy_y)` for **1.8 seconds** so the viewer sees the projectile hit/kill cleanly.
    - Smoothly pan back to `(player_x, player_y)` over 15 frames.
- **Trajectory Stabilization:** Pass all raw per-frame centers `(cx, cy)` through a **One-Euro Filter** (or Gaussian smoothing window `sigma=6`) to prevent high-frequency camera jitter. Save frame-by-frame crop coordinates to `temp/track_XX.json`.

### Module 4: `core/4_caption_engine.py` (Dynamic Subtitles)
- Convert `faster-whisper` word-level timestamps into a styled `.ass` (Advanced SubStation Alpha) subtitle file.
- Style rules: Bold sans-serif font (`Arial Black` or `Montserrat ExtraBold`), white text with thick black outline (`Outline=4`), active spoken word highlighted in bright yellow (`&H0000FFFF&`), positioned at `MarginV=520` (safe center-lower zone above YouTube Shorts UI).

### Module 5: `core/5_render_short.py` (9:16 Vertical Composition)
- Render final `1080x1920` video at `60fps` (or matching source FPS):
  - **If `facecam.enabled == true` in `config.yaml`:**
    - Top `1080x1420`: Dynamically tracked gameplay crop scaled to fill width.
    - Bottom `1080x500`: Streamer facecam cropped from `[cam_x, cam_y, cam_w, cam_h]` and scaled cleanly.
  - **If `facecam.enabled == false`:**
    - Center `1080x1420`: Dynamically tracked gameplay crop.
    - Top/Bottom bars: Gaussian-blurred (`boxblur=20:5`), zoomed copy of the gameplay filling `1080x1920`.
- Burn in `.ass` subtitles and render top 3-second hook banner via FFmpeg (`h264_nvenc` if NVIDIA GPU is present, otherwise `libx264 -crf 20 -preset fast`).

## 4. Coding & Execution Standards for OpenCode
1. **Verify Environment First:** Before running heavy scripts, check `ffmpeg -version` and `python -c "import torch, cv2; print(torch.cuda.is_available())"`.
2. **Modular Testing:** Always test new tracking or rendering logic on a single 10-second slice (`temp/test_slice.mp4`) before processing an entire 3-hour VOD.
3. **Graceful Fallbacks:** If OCR or HP-bar detection misses a frame due to heavy teamfight VFX, hold the previous valid `(cx, cy)` coordinate with exponential velocity decay rather than snapping back to screen center `(960, 540)`.
4. **Hardware Encoding:** Prefer `-c:v h264_nvenc -cq 21` on NVIDIA GPUs, `-c:v h264_amf` on AMD GPUs, and `-c:v libx264 -crf 20` on CPU.
