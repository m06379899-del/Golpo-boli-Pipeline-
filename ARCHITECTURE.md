# Golpo Boli — 2D Science Shorts Animation & Render Pipeline: Architecture

Status: Day 1 architecture spec + working starter implementation (v1.0.0).
Scope: turn scripts, voiceovers, generated clips / 2D illustrations and captions into finished
vertical Shorts for **Golpo Boli** (Bangla) and the English **"why science"** versions.

> Mahfuz has not shared an existing pipeline repo yet. This design is modular so existing code can be
> dropped in behind the same stage interfaces (see [Adapting existing code](#9-adapting-existing-pipeline-code)).

## 1. Goals & constraints

| Item | Decision |
|---|---|
| Canvas | **1080x1920, 9:16**, 30 fps (inputs at 24 fps, e.g. the 704x1280 generator clips, are converted) |
| Delivery | H.264 (libx264, high profile), yuv420p, +faststart, AAC 48 kHz 192 kbps |
| Duration | **35–45 s** target for Golpo Boli episodes (answer held to the end); platform limit 60 s. QA default window 5–60 s (configurable); optional soft warning outside 35–45 s |
| Languages | bn (Bangla) and en (English) variants per episode: own voiceover + own subtitles |
| Loudness | −14 LUFS integrated, −1.5 dBTP ceiling (safe for YouTube / Facebook / Instagram normalisation) |
| Text | Generated clips carry no text; all titles, captions and badges are composited by this pipeline |
| Safety | Never ask for Facebook / ElevenLabs passwords; never publish or push without Mahfuz's approval |

## 2. Pipeline overview

    02-scripts/  03-video-clips/  voiceover  music  overlays  subtitles (.srt/.json)
           │            │
           ▼            ▼
    ┌──────────────┐   episode manifest (JSON/YAML, schema v1.0)   ◄── scaffold
    │  manifest.py │──────────────────────────────────────────────┐
    └──────────────┘                                              │
                                                                  ▼
      per scene:  framing (cover | contain_blur | letterbox) ─► Ken Burns motion ─► 1080x1920 clip
                                                                  │   compositor.py + framing.py
                                                                  ▼
                          concat with transitions (cut | crossfade)  ── timeline
                                                                  │
           overlays (logo, badge, callouts, progress bar) ────────┤
           ASS subtitles bn/en (libass + HarfBuzz shaping) ───────┤   compositor.py + subtitles.py
                                                                  ▼
      audio: voiceover + music ► ducking ► fades ► 2-pass loudnorm   audio.py ──► mux
                                                                  ▼
                          out/<episode>_<lang>.mp4 (+ .render.json sidecar for --resume)
                                                                  │
                                                                  ▼
                      QA: pre-flight (manifest/assets/subs/fonts) + post-render (ffprobe/ffmpeg)   qa.py
                                                                  ▼
                                      batch.py: many manifests × languages, workers, JSON report

## 3. Modules

| Module | Responsibility |
|---|---|
| specs.py | Output spec constants and the Shorts/Reels **safe-zone** model (top 220, bottom 420, right 180, left 60 px) |
| framing.py | 9:16 framing modes, focal-point cover-crop math, Ken Burns presets (static, zoom_in, zoom_out, pan_left, pan_right) with smoothstep easing, safe-zone guide image |
| subtitles.py | SRT / VTT / JSON cue parsing, UTF-8 checks, cue validation (overlap, empty, reading speed, line length), ASS generation with Bangla/English fonts, safe placement, box/outline styles, optional karaoke word highlight |
| fonts.py | Bangla font discovery via fontconfig, automatic registration of stock Noto Bengali fonts, fallbacks (Noto Sans Bengali → Hind Siliguri → Noto Serif Bengali → Mina → Atma) |
| compositor.py | Per-scene rendering, stitching with cut/crossfade and timeline computation, timed PNG overlays (anchor + normalized position, opacity, fades), animated progress bar, subtitle burn-in, final encode |
| audio.py | Voiceover + music mix, sidechain ducking of music under voice, fades, looping music, two-pass EBU R128 loudnorm + limiter |
| manifest.py | Schema v1.0 validation, typed episode model, path resolution relative to the manifest, workspace **scaffold** from 02-scripts/ and 03-video-clips/manifest.csv |
| render.py | Single episode/language orchestration, input hashing and .render.json sidecar for resume |
| batch.py | Directory/list batch rendering, --lang bn/en/all, --workers, --resume, --dry-run, per-episode error isolation, batch_report.json |
| qa.py | Pre-flight and post-render QA, pass/warn/fail summary, JSON reports |
| cli.py | golpo-pipeline render / batch / qa / scaffold / safezone-preview / fonts |

## 4. Vertical 9:16 framing & 2D motion

* **cover** – scale to fill and crop; focal_point [x, y] (0..1) chooses what stays in frame.
* **contain_blur** – the whole source fitted inside 9:16 over a blurred, slightly darkened cover background. Best for wide diagrams.
* **letterbox** – fit with black bars.
* Scenes are composed at 2× (2160x3840) and resolved by zoompan, which avoids the jitter typical of Ken Burns on small sources.
* Stills get Ken Burns motion; video scenes keep playing (zoompan d=1) and may add motion.
* Transitions between scenes: cut or crossfade (crossfades overlap and shorten the timeline; the computed timeline is stored in the render sidecar).

## 5. Bangla & English captions

* Bengali needs complex-text shaping: conjuncts (যুক্তাক্ষর such as ক্ষ, জ্ঞ, ন্ত্র), pre-base vowel signs (ি ে ৈ drawn before the consonant) and reordered marks.
  Subtitles are therefore burned with ffmpeg's ass filter (**libass + HarfBuzz + FriBidi**). Pillow is only used for graphics and uses RAQM when it draws Bangla.
* Font choice: bn → Noto Sans Bengali (Bold), fallbacks Mina / Atma; en → Montserrat (fallbacks Poppins, Inter, Noto Sans).
* Style defaults: bold, white fill, black outline + shadow (or translucent box), about 2 lines, automatic wrapping.
* Placement: lower-safe position, bottom margin = bottom UI (420 px) + 40 px; side margins clear the right action buttons (180 px). Verified with safezone-preview.
* Optional highlight: karaoke gives a word-by-word colour sweep (uses word timings when present, otherwise distributes by word length).

## 6. Audio & voiceover sync

* The **scene timeline** defines the episode length. Voiceover starts at t=0 and is padded/trimmed to the timeline; music is looped to length, faded in/out and ducked under the voice (sidechaincompress).
* Subtitle cues are authored against the final timeline (after crossfades). Pre-flight QA warns about cues past the end.
* The final mix is normalised with two-pass loudnorm (linear) to −14 LUFS plus a limiter at −1.5 dBTP.
* Audio embedded in generated B-roll clips is discarded by default and replaced by the voiceover/music mix.
* Future: word-level alignment of the voiceover to auto-generate karaoke timings.

## 7. B-roll / 2D scene compositing

* Inputs: generated vertical clips (currently 704x1280 @ 24 fps), 2D illustrations (any aspect), diagram PNGs with alpha.
* Overlays: channel watermark/logo, episode badge, science callouts, progress bar; each with start/end, normalized position, anchor, width, opacity, fade.
* A safe-zone guide can be burned into preview renders (--safezone-guide), never for delivery.

## 8. Batch rendering & QA

* Batch over a folder of manifests; languages bn, en or all; parallel --workers; --resume skips outputs whose input hash (manifest + referenced files + pipeline version) is unchanged; failures are isolated per episode/language and reported in batch_report.json.
* **Pre-flight QA**: schema, missing files, subtitle encoding/overlaps/empty cues/reading speed/line length, Bangla font availability, planned duration.
* **Post-render QA**: resolution, aspect ratio, fps, duration limits, codecs, pixel format, faststart (moov before mdat), sample rate, silence/no-audio, integrated LUFS, true peak, leading/trailing silence, black frames, frozen frames.

## 9. Adapting existing pipeline code

If Mahfuz shares an existing pipeline:
1. Keep the manifest schema as the contract between authoring and rendering.
2. Map existing steps onto stages: ingest → framing/motion → transitions → overlays → subtitles → audio → encode → QA. Each stage is a function of files + manifest, so an existing implementation can replace one stage without touching the others.
3. Reuse existing presets by adding them to the framing / subtitle style tables.
4. Keep outputs and QA identical so old and new renders can be compared side by side.

## 10. Roadmap

* 35–45 s soft-duration warning in QA; per-platform export presets (YouTube Shorts / FB Reels / IG Reels).
* Auto captions from scripts (script outline → timed cues aligned to voiceover).
* Animated 2D elements (moving arrows, highlights, diagram builds) as overlay types.
* Thumbnail frame extraction for 04-thumbnails-titles/.
