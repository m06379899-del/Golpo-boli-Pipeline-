import sys
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples" / "demo"


@pytest.fixture(scope="session")
def demo_manifest(tmp_path_factory) -> Path:
    """Copy the demo example (manifest + assets) into a temp dir."""
    dst = tmp_path_factory.mktemp("demo") / "demo"
    shutil.copytree(DEMO, dst)
    if not (dst / "assets" / "subs_bn.srt").exists():
        subprocess.run([sys.executable, str(ROOT / "scripts" / "generate_demo_assets.py"), "--out", str(dst / "assets")], check=True)
    return dst / "demo_episode.json"


@pytest.fixture(scope="session")
def rendered(demo_manifest, tmp_path_factory):
    """Render the demo episode in bn and en once for integration tests."""
    from golpo_pipeline.render import render_episode

    out = tmp_path_factory.mktemp("render_out")
    results = {lg: render_episode(demo_manifest, lg, out, keep_work=True, log=lambda *_: None) for lg in ("bn", "en")}
    return out, results
