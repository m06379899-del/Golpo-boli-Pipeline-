from pathlib import Path

from golpo_pipeline.audio import AudioMixSpec, build_mix_filtergraph, measure_loudness, mix_audio


def test_graph_ducking():
    g, label = build_mix_filtergraph(AudioMixSpec(voiceover=Path("v"), music=Path("m")), 10.0, 0, 1, None)
    assert "sidechaincompress" in g and "amix" in g and label == "[mixout]"
    assert "aloop" in g


def test_graph_no_ducking_and_voice_only():
    g, _ = build_mix_filtergraph(AudioMixSpec(voiceover=Path("v"), music=Path("m"), ducking=False), 10.0, 0, 1, None)
    assert "sidechaincompress" not in g
    g, _ = build_mix_filtergraph(AudioMixSpec(voiceover=Path("v")), 10.0, 0, None, None)
    assert "amix" not in g


def test_graph_silence():
    g, _ = build_mix_filtergraph(AudioMixSpec(), 10.0, None, None, 0)
    assert "anullsrc" not in g and "[0:a]" in g


def test_mix_loudness_target(demo_manifest, tmp_path):
    a = demo_manifest.parent / "assets"
    out = tmp_path / "mix.wav"
    info = mix_audio(AudioMixSpec(voiceover=a / "voice_bn.wav", music=a / "music.wav"), 19.5, out)
    assert info["ducking"] is True
    m = measure_loudness(out)
    assert abs(float(m["input_i"]) - (-14.0)) < 1.0, m
    assert float(m["input_tp"]) <= -1.0
