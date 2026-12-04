"""El panorama de las unidades curadas y de las cabezas plegadas suena de verdad (MTK-10): la unidad panea su archivo
aunque su ganancia no supere a la de su madre, y silenciar una sub-unidad de una familia paneada deja residuo 0."""
from pathlib import Path

import numpy as np
import pytest
import soundfile

from zapada.mix_state import (
    CuratedMix, MixState, TrackSettings, base_term, is_original_mix, source_gains, source_pans,
)
from zapada.track_mix import StemSource, render_block

SAMPLE_RATE = 44100
FRAMES = 4000
STEMS = ("guitar", "other")
OTHER_ONLY = ("other",)


def write_tone(path: Path, frequency: float, channels: int) -> np.ndarray:
    tone = (0.25 * np.sin(2 * np.pi * frequency * np.arange(FRAMES) / SAMPLE_RATE)).astype(np.float32)
    soundfile.write(str(path), np.stack([tone] * channels, axis=1), SAMPLE_RATE, subtype="FLOAT")
    return tone


def make_sources(tmp_path: Path, channels: int) -> tuple[dict[str, StemSource], dict[str, np.ndarray]]:
    """Otros = saxo + resto + guitarra eléctrica; la familia de metales es el saxo; la guitarra eléctrica plegada es
    la misma señal que la pista SW de la guitarra."""
    tones = {"sax": write_tone(tmp_path / "sax.wav", 330.0, channels),
             "rest": write_tone(tmp_path / "rest.wav", 110.0, channels),
             "guitar": write_tone(tmp_path / "guitar.wav", 220.0, channels)}
    soundfile.write(str(tmp_path / "other.wav"), np.stack([tones["sax"] + tones["rest"] + tones["guitar"]] * channels, axis=1),
                    SAMPLE_RATE, subtype="FLOAT")
    files = {"other": "other.wav", "other/wind": "sax.wav", "other/saxophone": "sax.wav", "guitar": "guitar.wav",
             "other/electric-guitar": "guitar.wav"}
    return {name: StemSource(name, tmp_path / file, SAMPLE_RATE) for name, file in files.items()}, tones


def mixed(sources, state: MixState, curated: CuratedMix, stems: tuple[str, ...]) -> np.ndarray:
    """La mezcla de las pistas `stems` (y de sus unidades curadas); las otras fuentes quedan fuera."""
    names = {*stems, *curated.parents, *curated.folds}
    return render_block({name: source for name, source in sources.items() if name in names},
                        source_gains(state, stems, curated), 0, FRAMES, pans=source_pans(state, stems, curated))


@pytest.mark.parametrize("channels", [1, 2])
def test_muting_a_sub_unit_of_a_panned_family_leaves_no_residue(tmp_path, channels):
    curated = CuratedMix(parents={"other/wind": "other", "other/saxophone": "other/wind"},
                         subdivided_by_default=frozenset({"other/wind"}))
    sources, tones = make_sources(tmp_path, channels)
    state = MixState(tracks={"other/wind": TrackSettings(pan_percent=-100),
                             "other/saxophone": TrackSettings(is_muted=True)})
    result = mixed(sources, state, curated, OTHER_ONLY)
    assert np.max(np.abs(result - (tones["rest"] + tones["guitar"]))) < 1e-5


def test_a_unit_panned_hard_left_inside_a_centered_other_sounds_only_on_the_left(tmp_path):
    curated = CuratedMix(parents={"other/saxophone": "other"})
    sources, tones = make_sources(tmp_path, 1)
    state = MixState(tracks={"other/saxophone": TrackSettings(pan_percent=-100)})
    result = mixed(sources, state, curated, OTHER_ONLY)
    # La derecha pierde el saxo y solo queda el resto; la izquierda lo lleva con la ley de potencia (raíz de 2).
    others = tones["rest"] + tones["guitar"]
    assert np.max(np.abs(result[1] - others)) < 1e-5
    assert np.max(np.abs(result[0] - (others + np.sqrt(2.0) * tones["sax"]))) < 1e-5


def test_a_unit_pan_is_heard_even_if_its_gain_is_lower_than_its_mother(tmp_path):
    curated = CuratedMix(parents={"other/saxophone": "other"})
    sources, tones = make_sources(tmp_path, 1)
    state = MixState(tracks={"other/saxophone": TrackSettings(volume_percent=50, pan_percent=-100)})
    result = mixed(sources, state, curated, OTHER_ONLY)
    others = tones["rest"] + tones["guitar"]
    assert np.max(np.abs(result[1] - others)) < 1e-5
    assert np.max(np.abs(result[0] - (others + 0.5 * np.sqrt(2.0) * tones["sax"]))) < 1e-5


def test_a_folded_head_follows_the_pan_of_its_sw_track(tmp_path):
    curated = CuratedMix(parents={}, folds={"other/electric-guitar": "guitar"})
    sources, tones = make_sources(tmp_path, 1)
    state = MixState(tracks={"guitar": TrackSettings(pan_percent=100)})
    result = mixed(sources, state, curated, STEMS)
    # La guitarra SW suena a la derecha y la cabeza plegada (su misma señal dentro de Otros) la acompaña.
    others = tones["sax"] + tones["rest"]
    assert np.max(np.abs(result[0] - others)) < 1e-5
    assert np.max(np.abs(result[1] - (others + 2 * np.sqrt(2.0) * tones["guitar"]))) < 1e-5


def test_a_unit_with_the_pan_of_its_base_is_one_read_with_the_difference():
    curated = CuratedMix(parents={"other/saxophone": "other"})
    gains = source_gains(MixState(tracks={"other/saxophone": TrackSettings(is_muted=True)}), STEMS, curated)
    assert gains["other/saxophone"] == -1.0 and base_term("other/saxophone") not in gains


def test_a_curation_with_folds_and_no_units_does_not_fail():
    curated = CuratedMix(parents={}, folds={"other/piano": "guitar"})
    assert is_original_mix(MixState(), STEMS, curated)
    state = MixState(tracks={"guitar": TrackSettings(volume_percent=50)})
    gains = source_gains(state, STEMS, curated)
    assert gains["other/piano"] == pytest.approx(0.5 - 1.0)
    assert source_pans(state, STEMS, curated)["other/piano"] == 0.0
    assert not is_original_mix(state, STEMS, curated)
