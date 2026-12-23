# Golpo Boli — 2D Science Shorts Render Pipeline

Modular Python + FFmpeg pipeline that turns generated clips, 2D illustrations, voiceovers, music,
overlays and subtitles into finished **vertical 9:16 (1080x1920)** science Shorts for
**Golpo Boli** (Bangla) and English **"why science"** versions — ready for YouTube Shorts,
Facebook Reels and Instagram Reels.

* Vertical framing (cover / blurred-background contain / letterbox) and Ken Burns 2D motion
* Bangla + English burned-in subtitles with correct Bengali shaping (libass + HarfBuzz)
* Timed overlays: watermark/logo, episode badge, diagram callouts, animated progress bar
* Voiceover + music mixing with ducking, fades and −14 LUFS loudness normalisation
* Versioned JSON/YAML episode manifests, workspace scaffolding, batch rendering with resume
* Automated pre-flight and post-render QA with JSON reports

See [ARCHITECTURE.md](ARCHITECTURE.md) for the design and stage diagram.

## Repository layout

    .
    ├── ARCHITECTURE.md
    ├── README.md
    ├── pyproject.toml            # package metadata + golpo-pipeline console script
    ├── requirements.txt
    ├── src/golpo_pipeline/
    │   ├── specs.py              # output specs + Shorts/Reels safe-zone model
    │   ├── framing.py            # 9:16 framing, Ken Burns motion, safe-zone guide
    │   ├── subtitles.py          # SRT/JSON cues, validation, ASS generation (bn/en)
    │   ├── fonts.py              # Bangla font discovery / registration / fallbacks
    │   ├── compositor.py         # scenes, transitions, overlays, subtitle burn-in, encode
    │   ├── audio.py              # voiceover + music, ducking, fades, loudnorm
    │   ├── manifest.py           # manifest schema v1.0, validation, workspace scaffold
    │   ├── render.py             # single episode render + resume hashing
    │   ├── batch.py              # batch rendering + JSON summary
    │   ├── qa.py                 # pre-flight & post-render QA
    │   └── cli.py                # command-line interface
    ├── examples/demo/
    │   ├── demo_episode.json     # realistic bilingual demo manifest
    │   └── assets/               # generated demo scenes, overlays, audio, subtitles
    ├── scripts/generate_demo_assets.py
    └── tests/                    # unit + integration tests (pytest)

## Prerequisites

* **Python ≥ 3.10** with pillow, numpy, and optionally pyyaml (only for YAML manifests)
* **FFmpeg / ffprobe ≥ 5** built with libass, libharfbuzz and libfribidi (Debian/Ubuntu: sudo apt install ffmpeg)
* **A Bangla-capable font**, ideally **Noto Sans Bengali** (Debian/Ubuntu: sudo apt install fonts-noto-core).
  Mina and Atma also work. Check with:

      golpo-pipeline fonts
      fc-list :lang=bn

  If Noto Sans Bengali exists on disk but is not registered with fontconfig, the pipeline copies it
  into ~/.local/share/fonts/golpo-boli/ automatically.

### Install

    python3 -m venv .venv
    source .venv/bin/activate
    pip install -e ".[dev]"
    # or without installing the package:
    pip install -r requirements.txt
    export PYTHONPATH=src

## Quickstart: demo run

    # 1. (Re)generate synthetic demo assets: 2D science scenes, overlays, placeholder
    #    voiceover tones, music pad, Bangla + English subtitles
    python scripts/generate_demo_assets.py

    # 2. Pre-flight QA of the manifest
    golpo-pipeline qa examples/demo/demo_episode.json

    # 3. Render Bangla and English variants
    golpo-pipeline render examples/demo/demo_episode.json --lang all --out out

    # 4. Post-render QA
    golpo-pipeline qa out

    # 5. Safe-zone preview over a rendered frame
    golpo-pipeline safezone-preview --video out/demo-ep01-orbits_bn.mp4 --time 6.5 --out out/safezone.png

Outputs: out/demo-ep01-orbits_bn.mp4, out/demo-ep01-orbits_en.mp4, plus a .render.json
sidecar per output (input hash, timeline, audio info).

## CLI reference

| Command | Purpose |
|---|---|
| golpo-pipeline render MANIFEST [--lang bn/en/all] [--out DIR] [--resume] [--dry-run] [--keep-work] [--safezone-guide] [--qa] | Render one episode |
| golpo-pipeline batch INPUTS... [--lang bn/en/all] [--workers N] [--resume] [--dry-run] [--report FILE] [--qa] | Render a directory of manifests or a list of manifests; writes batch_report.json |
| golpo-pipeline qa TARGET [--lang ..] [--outputs DIR] [--report FILE] [--min-duration S] [--max-duration S] [--strict] [--json] [-v] | Pre-flight QA for a manifest (.json/.yaml), post-render QA for an .mp4 or a directory of .mp4s |
| golpo-pipeline scaffold [--workspace /workspace/golpo-boli] [--out manifests] [--overwrite] | Draft manifests from 03-video-clips/ (+ manifest.csv) and 02-scripts/ |
| golpo-pipeline safezone-preview [--video FILE] [--time S] [--lang bn/en] [--out PNG] | Draw the safe-zone guide, optionally over a video frame or image |
| golpo-pipeline fonts | List Bangla-capable fonts and the chosen defaults |

Exit codes: 0 success, 1 QA failure / failed batch job, 2 manifest or input error.

--resume skips an output when its .render.json input hash (manifest contents + referenced files +
pipeline version) matches. Batch failures are isolated: one broken episode does not stop the others.

## Manifest schema (v1.0)

    {
      "schema_version": "1.0",
      "episode_id": "demo-ep01-orbits",          // slug, used in output file names
      "title": {"bn": "...", "en": "..."},
      "base_dir": "assets",                      // optional, relative to the manifest file
      "output": {"width": 1080, "height": 1920, "fps": 30, "crf": 19, "preset": "medium"},
      "scenes": [
        {
          "id": "hook",
          "source": "scene1.png",                // image (.png/.jpg/.webp) or video (.mp4/.mov/...)
          "duration": 5.0,                       // seconds; videos default to their own length, images to 4 s
          "start": 0.0,                          // optional in-point for videos
          "framing": {"mode": "contain_blur", "focal_point": [0.5, 0.5]},   // or "cover" / "letterbox"
          "motion": {"preset": "zoom_in", "amount": 0.12},   // static|zoom_in|zoom_out|pan_left|pan_right
          "transition_out": {"type": "crossfade", "duration": 0.5}          // or "cut"
        }
      ],
      "overlays": [
        {"id": "watermark", "source": "logo.png", "position": {"x": 0.07, "y": 0.125},
         "anchor": "top_left", "width": 0.34, "opacity": 0.9, "start": 0, "end": null, "fade": 0.3},
        {"id": "progress", "type": "progress_bar", "position": {"x": 0.5, "y": 0.772},
         "width": 0.86, "height_px": 12, "color": "#FFD23F"}
      ],
      "audio": {
        "music": {"source": "music.wav"},        // or a plain path
        "music_volume_db": -18, "voice_volume_db": 0,
        "ducking": true, "fade_in": 0.6, "fade_out": 1.2,
        "loudness_normalize": true, "target_lufs": -14, "true_peak": -1.5
      },
      "variants": {
        "bn": {"voiceover": "voice_bn.wav",
               "subtitles": {"source": "subs_bn.srt",
                             "style": {"position": "lower", "highlight": "karaoke"}}},
        "en": {"voiceover": "voice_en.wav",
               "subtitles": {"source": "subs_en.srt", "style": {"box": true}}}
      }
    }

Notes:

* Paths are resolved relative to base_dir (default: the manifest's folder). Absolute paths work too.
* subtitles may be an SRT/VTT path, a JSON cue-list path, an inline cue list
  ([{"start": 0.3, "end": 3.6, "text": "..."}]), or an object with source/cues, style, burn.
* Subtitle style options: font, font_size, bold, primary_color, highlight_color, outline_color,
  outline, shadow, box, box_opacity, position (lower/middle/upper), margin_bottom,
  highlight (none/karaoke), fade_ms, max_line_chars.
* Overlay anchor: top_left, top_center, top_right, center_left, center, center_right,
  bottom_left, bottom_center, bottom_right. position is normalised (0..1) on the 1080x1920 canvas.
* Episode length = sum of scene durations minus crossfade overlaps. Audio is padded/trimmed to it.

## Safe zones & Shorts/Reels specs

| Spec | Value |
|---|---|
| Resolution / aspect | 1080x1920, 9:16 |
| Frame rate | 30 fps (24 fps sources are converted) |
| Video | H.264 high, yuv420p, CRF ~19, +faststart |
| Audio | AAC, 48 kHz, stereo, 192 kbps |
| Loudness | −14 LUFS integrated, ≤ −1.5 dBTP |
| Duration | 35–45 s typical Golpo Boli episode; ≤ 60 s for Shorts (QA default 5–60 s) |

Default safe-zone margins (conservative union of YouTube Shorts, Facebook Reels, Instagram Reels UI):

| Edge | Margin | Why |
|---|---|---|
| Top | 220 px | status bar, search / camera icons |
| Bottom | 420 px | channel handle, caption, audio strip, progress UI |
| Right | 180 px | like / comment / share / remix buttons |
| Left | 60 px | small padding |

Subtitles sit in the lower safe band (bottom edge at 1920 − 460 = 1460 px), clear of the bottom UI,
and never extend into the right button column. Use safezone-preview to check a frame visually.

## QA checks

**Pre-flight (manifest):** schema validity, referenced files exist, subtitle UTF-8 encoding, overlapping
cues, empty cues, reading speed (CPS), long lines, cues past the end, Bangla font availability,
planned duration.

**Post-render (video):** resolution, 9:16 aspect, fps, duration limits, H.264, yuv420p, faststart
(moov before mdat), AAC, sample rate, silent audio, integrated loudness, true peak, leading/trailing
silence, black frames (blackdetect), frozen frames (freezedetect).

Each run prints a PASS/WARN/FAIL summary; JSON reports are written next to videos (*.qa.json) or to --report.

## Tests

    pip install -e ".[dev]"
    pytest -q

Integration tests render the demo episode in both languages (about 1–2 minutes).

## Publishing to GitHub (only after Mahfuz approves)

Nothing is pushed automatically. Once Mahfuz approves a repository:

    cd /workspace/golpo-boli/05-pipeline-code
    git remote add origin git@github.com:<owner>/<repo>.git   # or the HTTPS URL
    git push -u origin main

Rendered videos (out/, *.mp4) are git-ignored, except the small demo source clip under
examples/demo/assets/. Never commit credentials; the pipeline never needs Facebook or ElevenLabs passwords.
