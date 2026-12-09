"""El ecualizador suena igual en los 3 caminos de render (COMP-18): la mezcla en vivo, el proxy de Optimizar y el audio
de la exportación de video, con la ganancia de cada banda medida con senoidales a ±0,5 dB."""
from __future__ import annotations

import io
import math
import multiprocessing

import numpy as np
import pytest
import soundfile
from mix_work import RATE, make_mix_work

from zapada.audio.equalizer import EqSettings, chain_response_db, non_flat
from zapada.audio.mix_pipeline import MixPipeline
from zapada.audio.mix_proxy import RENDER_STEP, render_proxy
from zapada.audio.track_mix import open_sources
from zapada.progress import ProgressReporter
from zapada.works.video_export import ExportRequest, plan_audio, render_audio

SECONDS = 2.0
SOURCE_LEVEL = 0.2

CASES = [
    pytest.param(EqSettings(low_db=9.0), 40.0, id="low-shelf"),
    pytest.param(EqSettings(mid_db=8.0, mid_hz=1500.0), 1500.0, id="mid-band"),
    pytest.param(EqSettings(mid_db=-8.0, mid_hz=600.0), 600.0, id="mid-cut"),
    pytest.param(EqSettings(high_db=-10.0), 12000.0, id="high-shelf"),
    pytest.param(EqSettings(high_pass_hz=300.0), 100.0, id="high-pass"),
]


def measured_gain_db(audio: np.ndarray) -> float:
    """Ganancia de la salida respecto de la senoidal de entrada, medida en el tramo estable del medio."""
    steady = audio[RATE // 2:RATE + RATE // 2, 0]
    return 20 * math.log10(float(np.sqrt(np.mean(steady ** 2))) / (SOURCE_LEVEL / math.sqrt(2)))


def make_work(tmp_path, frequency: float):
    return make_mix_work(tmp_path / "obra", seconds=SECONDS, tones={"bass": frequency})


def live_render(paths, eqs) -> np.ndarray:
    sources = open_sources({"bass": str(paths.stems_dir / "bass.wav")}, RATE)
    pipeline = MixPipeline(sources, RATE, int(SECONDS * RATE), gains={"bass": 1.0}, eqs=eqs)
    try:
        return np.hstack([pipeline.read(1024) for _ in range(int(RATE * SECONDS) // 1024)]).T
    finally:
        pipeline.close()


def proxy_render(paths, eqs) -> np.ndarray:
    output = paths.root / "proxy.flac"
    reporter = ProgressReporter(io.StringIO())
    reporter.start(RENDER_STEP)
    render_proxy(paths.root, output, 1.0, 0, False, {"bass": 1.0}, reporter, eqs=eqs)
    return soundfile.read(str(output), dtype="float32")[0]


def export_render(paths, eqs) -> np.ndarray:
    request = ExportRequest(work_root=paths.root, output=paths.root / "salida.mp4", gains={"bass": 1.0},
                            equalizers=eqs)
    plan = plan_audio(request, paths)
    assert plan.equalizers == eqs
    output = paths.root / "audio.wav"
    progress = multiprocessing.Value("d", 0.0)
    errors = multiprocessing.Queue()
    render_audio(plan, output, progress, errors)
    assert errors.empty()
    return soundfile.read(str(output), dtype="float32")[0]


@pytest.mark.parametrize("settings,frequency", CASES)
@pytest.mark.parametrize("render", [live_render, proxy_render, export_render],
                         ids=["live", "proxy", "export"])
def test_each_band_gain_is_the_designed_one_on_every_render_path(tmp_path, render, settings, frequency):
    paths = make_work(tmp_path, frequency)
    chain = non_flat(settings)
    expected = chain_response_db(chain, frequency, RATE)
    assert measured_gain_db(render(paths, {"bass": chain})) == pytest.approx(expected, abs=0.5)


def test_the_three_paths_sound_the_same(tmp_path):
    paths = make_work(tmp_path, 800.0)
    eqs = {"bass": non_flat(EqSettings(low_db=5.0, mid_db=-6.0, mid_hz=800.0, high_db=3.0, high_pass_hz=120.0))}
    live, proxy, export = live_render(paths, eqs), proxy_render(paths, eqs), export_render(paths, eqs)
    assert measured_gain_db(live) == pytest.approx(measured_gain_db(proxy), abs=0.2)
    assert measured_gain_db(proxy) == pytest.approx(measured_gain_db(export), abs=0.2)


def test_a_flat_mix_is_untouched(tmp_path):
    paths = make_work(tmp_path, 440.0)
    assert measured_gain_db(live_render(paths, {})) == pytest.approx(0.0, abs=0.05)
