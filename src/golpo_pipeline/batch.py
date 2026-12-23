"""Batch rendering of episode manifests with parallelism, resume and error isolation."""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from .manifest import ManifestError, load_manifest
from .render import RenderResult, render_episode

MANIFEST_SUFFIXES = (".json", ".yaml", ".yml")


def discover_manifests(inputs: list[Path | str]) -> list[Path]:
    found: list[Path] = []
    for item in inputs:
        p = Path(item)
        if p.is_dir():
            for f in sorted(p.iterdir()):
                if f.suffix.lower() in MANIFEST_SUFFIXES and not f.name.startswith(".") \
                        and not f.name.endswith((".render.json", ".qa.json", ".batch.json")):
                    found.append(f)
        elif p.is_file():
            found.append(p)
        else:
            raise FileNotFoundError(f"No such manifest or directory: {p}")
    seen, out = set(), []
    for f in found:
        r = f.resolve()
        if r not in seen:
            seen.add(r)
            out.append(f)
    return out


def resolve_langs(requested: str, available: dict) -> list[str]:
    if requested == "all":
        return [lg for lg in ("bn", "en") if lg in available]
    return [requested] if requested in available else []


def run_batch(inputs: list[Path | str], out_dir: Path | str, lang: str = "all", workers: int = 1,
             resume: bool = False, dry_run: bool = False, report_path: Path | str | None = None,
             keep_work: bool = False, safezone_guide: bool = False, log=print) -> dict:
    t0 = time.time()
    out_dir = Path(out_dir)
    manifests = discover_manifests(inputs)
    jobs: list[tuple] = []
    results: list[dict] = []
    for mp in manifests:
        try:
            m = load_manifest(mp)
        except (ManifestError, OSError) as exc:
            results.append(RenderResult(mp.stem, "-", "", "failed", error=f"manifest error: {exc}").to_dict()
                           | {"manifest": str(mp)})
            continue
        langs = resolve_langs(lang, m.variants)
        if not langs:
            results.append(RenderResult(m.episode_id, lang, "", "skipped",
                                        error=f"no '{lang}' variant").to_dict() | {"manifest": str(mp)})
        for lg in langs:
            jobs.append((m, lg))

    def work(job):
        m, lg = job
        try:
            r = render_episode(m, lg, out_dir, resume=resume, dry_run=dry_run, keep_work=keep_work,
                               safezone_guide=safezone_guide, log=log)
            return r.to_dict() | {"manifest": str(m.path)}
        except Exception as exc:  # isolate failures per episode/language
            log(f"[{m.episode_id}/{lg}] FAILED: {exc}")
            return RenderResult(m.episode_id, lg, str(out_dir / f"{m.episode_id}_{lg}.mp4"), "failed",
                                error=str(exc)).to_dict() | {"manifest": str(m.path)}

    if workers and workers > 1:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(work, j) for j in jobs]
            for f in as_completed(futs):
                results.append(f.result())
    else:
        for j in jobs:
            results.append(work(j))

    results.sort(key=lambda r: (r["episode_id"], r["lang"]))
    counts = {s: sum(1 for r in results if r["status"] == s) for s in ("rendered", "skipped", "planned", "failed")}
    summary = {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "inputs": [str(i) for i in inputs],
        "output_dir": str(out_dir),
        "lang": lang,
        "workers": workers,
        "resume": resume,
        "dry_run": dry_run,
        "manifests": len(manifests),
        "jobs": len(results),
        "counts": counts,
        "elapsed_s": round(time.time() - t0, 2),
        "results": results,
    }
    if report_path is None and not dry_run:
        report_path = out_dir / "batch_report.json"
    if report_path is not None:
        rp = Path(report_path)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        summary["report_path"] = str(rp)
    return summary
