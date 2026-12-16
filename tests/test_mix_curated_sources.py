"""The curated units in the mix engine: negative gains (subtracting a unit from Others), meter with the
gain it is heard with, change of the track set without cutting the output and proxy render with the units."""
from __future__ import annotations

import io
import time
from pathlib import Path

import numpy as np
import pytest
import soundfile
from curated_work import write_curation
from mix_work import RATE, make_mix_work, write_tone

from zapada.audio.mix_host import MixHost
from zapada.audio.mix_proxy import mix_source_paths, render_proxy
from zapada.audio.track_mix import open_sources, render_block
from zapada.progress import ProgressReporter
from zapada.separation.curated_tracks import read_curated_tracks
from zapada.separation.stems import read_manifest

TONES = {"bass": 110.0, "guitar": 330.0, "other": 500.0}


def test_a_negative_gain_subtracts_the_track(tmp_path):
    write_tone(tmp_path / "other.wav", 500.0, 0.2)
    write_tone(tmp_path / "unit.wav", 500.0, 0.2)
    sources = open_sources({"other": str(tmp_path / "other.wav"), "unit": str(tmp_path / "unit.wav")}, RATE)
    block = render_block(sources, {"other": 1.0, "unit": -1.0}, 0, 1000)
    assert float(np.max(np.abs(block))) == pytest.approx(0.0, abs=1e-6)


def test_the_meter_of_a_unit_uses_the_gain_it_is_heard_with(tmp_path):
    write_tone(tmp_path / "unit.wav", 500.0, 0.2)
    sources = open_sources({"unit": str(tmp_path / "unit.wav")}, RATE)
    peaks: dict[str, float] = {}
    render_block(sources, {"unit": -1.0}, 0, 1000, peaks=peaks, meter_gains={"unit": 0.0})
    assert peaks["unit"] == (0.0, 0.0)
    render_block(sources, {"unit": -0.5}, 0, 1000, peaks=peaks)
    assert peaks["unit"] == pytest.approx((0.1, 0.1), abs=1e-3)


@pytest.fixture
def band(tmp_path):
    paths = make_mix_work(tmp_path / "work", seconds=3.0, tones=TONES)
    write_curation(paths, seconds=3.0)
    return paths


def test_the_mix_sources_add_the_units_and_the_folded_heads(band):
    files = mix_source_paths(band, read_manifest(band.stems_manifest_file), read_curated_tracks(band.curation_file))
    assert set(files) == {"bass", "guitar", "other", "other/woodwind", "other/clarinet", "other/saxophone",
                          "other/organ", "other/accordion", "other/electric-guitar"}
    assert Path(files["other/saxophone"]).as_posix().endswith("heads/other/saxophone.flac")
    assert set(mix_source_paths(band, read_manifest(band.stems_manifest_file), None)) == set(TONES)


def test_changing_the_sources_keeps_the_output_open_and_the_position(band):
    manifest = read_manifest(band.stems_manifest_file)
    files = mix_source_paths(band, manifest, read_curated_tracks(band.curation_file))
    host = MixHost()
    try:
        gains = {name: 1.0 for name in TONES}
        assert host.handle(("load", {name: files[name] for name in TONES}, RATE, gains, (1.0, 0, False)))[0] == \
            "loaded"
        assert host.handle(("open",))[0] == "opened"
        host.handle(("seek", 1.0, False))
        host.handle(("play", True))
        time.sleep(0.2)
        assert host.handle(("sources", files, {**gains, "other/saxophone": -1.0}, {"other/saxophone": 0.0})) is None
        assert host.output.is_open and set(host.output.pipeline.sources) == set(files)
        assert host.output.media_frame() / RATE == pytest.approx(1.2, abs=0.15)
        assert host.output.pipeline.gains["other/saxophone"] == -1.0
    finally:
        host.close()


def test_the_proxy_renders_the_curated_units(band):
    """With Sax on S the proxy sounds only the unit's file: the render reads the units like the live mix."""
    output = band.root / "proxy.flac"
    reporter = ProgressReporter(io.StringIO())
    reporter.start("render-mix")
    gains = {"bass": 0.0, "guitar": 0.0, "other": 0.0, "other/saxophone": 1.0}
    render_proxy(band.root, output, 1.0, 0, True, gains, reporter)
    audio, _rate = soundfile.read(str(output), dtype="float32")
    spectrum = np.abs(np.fft.rfft(audio[RATE:2 * RATE, 0] * np.hanning(RATE)))
    assert np.fft.rfftfreq(RATE, 1 / RATE)[np.argmax(spectrum)] == pytest.approx(540, abs=5)
