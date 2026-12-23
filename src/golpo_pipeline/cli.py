"""Command-line interface for the Golpo Boli pipeline."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from . import __version__
from .batch import run_batch
from .fonts import bangla_fonts, ensure_fonts_registered, pick_font
from .framing import render_safezone_guide
from .manifest import ManifestError, load_manifest, scaffold_from_workspace
from .qa import QAThresholds, format_report, post_render, preflight, write_report
from .render import RenderError, render_episode
from .subtitles import SubtitleStyle, subtitle_band


def _langs(m, lang: str) -> list[str]:
    if lang == "all":
        return [lg for lg in ("bn", "en") if lg in m.variants]
    return [lang]


def cmd_render(a) -> int:
    m = load_manifest(a.manifest)
    rc = 0
    for lg in _langs(m, a.lang):
        try:
            r = render_episode(m, lg, a.out, resume=a.resume, dry_run=a.dry_run, keep_work=a.keep_work,
                               safezone_guide=a.safezone_guide)
            if r.status in ("skipped", "planned"):
                print(f"[{m.episode_id}/{lg}] {r.status}: {r.output}")
            if a.qa and r.status in ("rendered", "skipped"):
                rep = post_render(r.output)
                write_report(rep, Path(r.output).with_suffix(".qa.json"))
                print(format_report(rep, a.verbose))
                rc |= 1 if rep["status"] == "fail" else 0
        except (RenderError, RuntimeError) as exc:
            print(f"[{m.episode_id}/{lg}] FAILED: {exc}", file=sys.stderr)
            rc = 1
    return rc


def cmd_batch(a) -> int:
    s = run_batch(a.inputs, a.out, lang=a.lang, workers=a.workers, resume=a.resume, dry_run=a.dry_run,
                  report_path=a.report, keep_work=a.keep_work, safezone_guide=a.safezone_guide)
    c = s["counts"]
    print(f"Batch: {s['jobs']} job(s) - rendered {c['rendered']}, skipped {c['skipped']}, "
          f"planned {c['planned']}, failed {c['failed']} ({s['elapsed_s']}s)")
    if s.get("report_path"):
        print(f"Report: {s['report_path']}")
    if a.dry_run:
        for r in s["results"]:
            print(f"  {r['status']:8s} {r['episode_id']}/{r['lang']} -> {r['output']}")
    rc = 1 if c["failed"] else 0
    if a.qa and not a.dry_run:
        for r in s["results"]:
            if r["status"] in ("rendered", "skipped") and Path(r["output"]).exists():
                rep = post_render(r["output"])
                write_report(rep, Path(r["output"]).with_suffix(".qa.json"))
                print(format_report(rep, a.verbose))
                rc |= 1 if rep["status"] == "fail" else 0
    return rc


def cmd_qa(a) -> int:
    target = Path(a.target)
    reports = []
    th = QAThresholds(min_duration=a.min_duration, max_duration=a.max_duration)
    if target.suffix.lower() in (".json", ".yaml", ".yml"):
        reports.append(preflight(target, a.lang))
        if a.outputs:
            try:
                m = load_manifest(target)
                for lg in _langs(m, a.lang):
                    vp = Path(a.outputs) / f"{m.episode_id}_{lg}.mp4"
                    reports.append(post_render(vp, th))
            except ManifestError:
                pass
    elif target.is_dir():
        for vp in sorted(target.glob("*.mp4")):
            reports.append(post_render(vp, th))
    else:
        reports.append(post_render(target, th))
    rc = 0
    for rep in reports:
        print(format_report(rep, a.verbose))
        if rep["status"] == "fail" or (a.strict and rep["status"] == "warn"):
            rc = 1
    if a.report:
        out = reports[0] if len(reports) == 1 else {"kind": "qa_multi", "reports": reports,
                                                   "status": "fail" if rc else "pass"}
        write_report(out, a.report)
        print(f"Report: {a.report}")
    elif len(reports) == 1 and reports[0]["kind"] == "post_render" and target.suffix.lower() == ".mp4":
        write_report(reports[0], target.with_suffix(".qa.json"))
    if a.json:
        print(json.dumps(reports if len(reports) > 1 else reports[0], ensure_ascii=False, indent=2))
    return rc


def cmd_scaffold(a) -> int:
    res = scaffold_from_workspace(a.workspace, a.out, overwrite=a.overwrite)
    if not res:
        print(f"No clips found under {Path(a.workspace) / '03-video-clips'}; nothing scaffolded.")
        return 0
    for r in res:
        print(f"{r['status']:8s} {r['episode_id']} -> {r['manifest']}")
    return 0


def cmd_safezone(a) -> int:
    bg = None
    tmp = None
    if a.video:
        src = Path(a.video)
        if src.suffix.lower() in (".mp4", ".mov", ".mkv", ".webm"):
            tmp = Path(a.out).with_suffix(".frame.png")
            tmp.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", str(a.time), "-i", str(src),
                            "-frames:v", "1", str(tmp)], check=True)
            bg = tmp
        else:
            bg = src
    band = subtitle_band(SubtitleStyle(), a.lang)
    p = render_safezone_guide(a.out, background=bg, subtitle_band=band)
    if tmp and tmp.exists() and not a.keep_frame:
        tmp.unlink()
    print(f"Safe-zone preview: {p}")
    return 0


def cmd_fonts(a) -> int:
    ensure_fonts_registered(verbose=True)
    fonts = bangla_fonts()
    print("Bangla-capable fonts:")
    for f in sorted({(f.family, f.path) for f in fonts}):
        print(f"  {f[0]:24s} {f[1]}")
    print(f"Default bn subtitle font: {pick_font('bn')}")
    print(f"Default en subtitle font: {pick_font('en')}")
    return 0 if fonts else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="golpo-pipeline", description="Golpo Boli 9:16 2D science Shorts render pipeline")
    p.add_argument("--version", action="version", version=f"golpo-pipeline {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    r = sub.add_parser("render", help="render one episode manifest")
    r.add_argument("manifest")
    r.add_argument("--lang", choices=["bn", "en", "all"], default="all")
    r.add_argument("--out", default="out")
    r.add_argument("--resume", action="store_true", help="skip if output is up to date (input hash)")
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--keep-work", action="store_true", help="keep intermediate files in out/.work")
    r.add_argument("--safezone-guide", action="store_true", help="burn the safe-zone guide into the output (preview only)")
    r.add_argument("--qa", action="store_true", help="run post-render QA afterwards")
    r.add_argument("-v", "--verbose", action="store_true")
    r.set_defaults(func=cmd_render)

    b = sub.add_parser("batch", help="render many manifests (files or directories)")
    b.add_argument("inputs", nargs="+")
    b.add_argument("--lang", choices=["bn", "en", "all"], default="all")
    b.add_argument("--out", default="out")
    b.add_argument("--workers", type=int, default=1)
    b.add_argument("--resume", action="store_true")
    b.add_argument("--dry-run", action="store_true")
    b.add_argument("--report", help="path for the JSON batch summary")
    b.add_argument("--keep-work", action="store_true")
    b.add_argument("--safezone-guide", action="store_true")
    b.add_argument("--qa", action="store_true")
    b.add_argument("-v", "--verbose", action="store_true")
    b.set_defaults(func=cmd_batch)

    q = sub.add_parser("qa", help="pre-flight QA on a manifest, or post-render QA on video(s)")
    q.add_argument("target", help="manifest .json/.yaml, rendered .mp4, or directory of .mp4 files")
    q.add_argument("--lang", choices=["bn", "en", "all"], default="all")
    q.add_argument("--outputs", help="with a manifest: also post-render QA its outputs in this directory")
    q.add_argument("--report", help="write JSON QA report here")
    q.add_argument("--min-duration", type=float, default=5.0)
    q.add_argument("--max-duration", type=float, default=60.0)
    q.add_argument("--strict", action="store_true", help="treat warnings as failure (exit code 1)")
    q.add_argument("--json", action="store_true", help="print the JSON report")
    q.add_argument("-v", "--verbose", action="store_true", help="show passing checks too")
    q.set_defaults(func=cmd_qa)

    s = sub.add_parser("scaffold", help="draft manifests from /workspace/golpo-boli style folders")
    s.add_argument("--workspace", default="/workspace/golpo-boli")
    s.add_argument("--out", default="manifests")
    s.add_argument("--overwrite", action="store_true")
    s.set_defaults(func=cmd_scaffold)

    z = sub.add_parser("safezone-preview", help="draw the Shorts/Reels safe-zone guide")
    z.add_argument("--video", help="optional video or image to draw the guide over")
    z.add_argument("--time", type=float, default=1.0, help="timestamp for video frame grab")
    z.add_argument("--lang", choices=["bn", "en"], default="bn")
    z.add_argument("--out", default="out/safezone_preview.png")
    z.add_argument("--keep-frame", action="store_true")
    z.set_defaults(func=cmd_safezone)

    f = sub.add_parser("fonts", help="list Bangla-capable fonts and chosen defaults")
    f.set_defaults(func=cmd_fonts)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ManifestError, RenderError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
