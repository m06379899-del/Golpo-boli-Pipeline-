import copy
import csv
import json

import pytest

from golpo_pipeline.manifest import (ManifestError, load_manifest, load_manifest_data, scaffold_from_workspace,
                                     scene_durations, timeline_duration, validate_manifest_data)


def test_demo_manifest_valid(demo_manifest):
    m = load_manifest(demo_manifest)
    assert m.episode_id == "demo-ep01-orbits"
    assert set(m.variants) == {"bn", "en"}
    assert len(m.scenes) == 4 and len(m.overlays) == 4
    assert m.music and m.music.exists()
    assert m.variants["bn"].subtitles_path.exists()
    assert timeline_duration(scene_durations(m), m.scenes) == pytest.approx(19.5)


def _data(demo_manifest):
    return copy.deepcopy(load_manifest_data(demo_manifest))


@pytest.mark.parametrize("mutate,needle", [
    (lambda d: d.update(schema_version="0.9"), "schema_version"),
    (lambda d: d.update(scenes=[]), "scenes"),
    (lambda d: d["scenes"][0].update(framing="stretch"), "framing"),
    (lambda d: d["scenes"][0].update(motion="spin"), "motion"),
    (lambda d: d["scenes"][0].update(transition_out={"type": "wipe"}), "transition_out"),
    (lambda d: d.update(variants={"fr": {}}), "unsupported language"),
    (lambda d: d["output"].update(width=1920, height=1080), "1080x1920"),
    (lambda d: d["overlays"][0].pop("source"), "source"),
])
def test_invalid_manifests(demo_manifest, mutate, needle):
    d = _data(demo_manifest)
    mutate(d)
    errors, _ = validate_manifest_data(d)
    assert any(needle in e for e in errors), errors


def test_load_invalid_raises(demo_manifest, tmp_path):
    d = _data(demo_manifest)
    d["schema_version"] = "2"
    p = tmp_path / "bad.json"
    p.write_text(json.dumps(d))
    with pytest.raises(ManifestError):
        load_manifest(p)


def test_yaml_manifest(demo_manifest, tmp_path):
    yaml = pytest.importorskip("yaml")
    d = _data(demo_manifest)
    d["base_dir"] = str(demo_manifest.parent / "assets")
    p = tmp_path / "demo.yaml"
    p.write_text(yaml.safe_dump(d, allow_unicode=True), encoding="utf-8")
    m = load_manifest(p)
    assert m.episode_id == "demo-ep01-orbits" and m.scenes[0].source.exists()


def test_scaffold_from_workspace(demo_manifest, tmp_path):
    ws = tmp_path / "ws"
    clips = ws / "03-video-clips"
    scripts = ws / "02-scripts"
    clips.mkdir(parents=True)
    scripts.mkdir()
    src = demo_manifest.parent / "assets"
    (clips / "clip-001.png").write_bytes((src / "scene1_orbits.png").read_bytes())
    (clips / "clip-002.png").write_bytes((src / "scene2_atom.png").read_bytes())
    (clips / "topic-007-a.png").write_bytes((src / "scene4_ocean.png").read_bytes())
    with (clips / "manifest.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["clip_id", "filename", "topic_id", "topic_title"])
        w.writerow(["clip-001", "clip-001.png", "PENDING_SYNC", "PENDING_SYNC"])
        w.writerow(["clip-002", "clip-002.png", "T012", "Some topic"])
    (scripts / "script-007.md").write_text("# outline")
    res = scaffold_from_workspace(ws, tmp_path / "manifests")
    ids = sorted(r["episode_id"] for r in res)
    assert ids == ["T012", "clip-001", "topic-007"]
    m = load_manifest(tmp_path / "manifests" / "topic-007.json")
    assert m.data["sources"]["scripts"] and m.data["sources"]["scripts"][0].endswith("script-007.md")
    again = scaffold_from_workspace(ws, tmp_path / "manifests")
    assert all(r["status"] == "exists" for r in again)
