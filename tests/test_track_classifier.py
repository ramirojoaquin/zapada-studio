"""Our track instrument classifier: the windows it hears, what it hears in them, the track's judgement and the name it
gives (an instrument, or its family when the instrument is unsure), and its model downloaded on first use."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile

from zapada.audio.sound_network import SoundClassifier
from zapada.errors import CodedError
from zapada.runtime.model_downloads import load_models
from zapada.separation import track_classifier
from zapada.separation.curation import TAXONOMY
from zapada.separation.track_classifier import (
    CLASSES,
    FAMILIES,
    INSTRUMENTS,
    MEL_BANDS,
    PATCH_FRAMES,
    SAMPLE_RATE,
    WINDOW_SAMPLES,
    TrackJudgement,
    aggregate,
    judge_track,
    name_track,
    select_windows,
    targets_of,
    track_patches,
)


def test_every_class_is_a_head_of_the_taxonomy_and_the_families_are_families():
    assert all(name in TAXONOMY for name in CLASSES)
    assert all(TAXONOMY[name].is_family for name in FAMILIES)
    assert not any(TAXONOMY[name].is_family for name in INSTRUMENTS)


def test_a_sound_is_its_instrument_and_every_family_above_it():
    assert targets_of("saxophone") == ("saxophone", "woodwind", "wind")
    assert targets_of("trumpet") == ("trumpet", "brass", "wind")
    assert targets_of("viola") == ("viola", "bowed_strings")
    assert targets_of("bowed_strings") == ("bowed_strings",)
    assert targets_of("accordion") == ("accordion",)


def test_only_the_windows_that_sound_are_heard():
    loud = np.full(WINDOW_SAMPLES, 0.1, dtype=np.float32)
    quiet = np.full(WINDOW_SAMPLES, 0.0001, dtype=np.float32)
    signal = np.concatenate([loud, quiet, loud, np.zeros(WINDOW_SAMPLES, dtype=np.float32)])
    assert select_windows(signal).shape == (2, WINDOW_SAMPLES)
    assert select_windows(np.zeros(SAMPLE_RATE, dtype=np.float32)).shape[0] == 0
    assert select_windows(loud[:SAMPLE_RATE]).shape == (1, WINDOW_SAMPLES)
    many = np.tile(loud, 40)
    assert select_windows(many).shape[0] == track_classifier.MAX_WINDOWS


def test_a_patch_holds_the_level_and_the_attacks_from_0_to_1():
    times = np.arange(WINDOW_SAMPLES) / SAMPLE_RATE
    tone = (np.sin(2 * np.pi * 440 * times) * (times > 1.0)).astype(np.float32)
    patches = track_patches(tone[None, :])
    assert patches.shape == (1, 2, MEL_BANDS, PATCH_FRAMES)
    assert patches.min() >= 0.0 and patches.max() <= 1.0
    level, rise = patches[0]
    onset = int(1.0 * SAMPLE_RATE / track_classifier.HOP_LENGTH)
    assert level[:, onset + 4:].max() == pytest.approx(1.0)
    assert rise[:, onset - 1:onset + 3].max() > 0.5 and rise[:, onset + 6:].max() < 0.2
    assert track_patches(np.zeros((0, WINDOW_SAMPLES), np.float32)).shape == (0, 2, MEL_BANDS, PATCH_FRAMES)


def test_the_track_weighs_each_window_by_its_presence():
    probabilities = np.array([[0.9, 0.1], [0.1, 0.9]], np.float32)
    judgement = aggregate(probabilities, np.array([1.0, 0.0], np.float32), ("flute", "violin"))
    assert judgement.scores == pytest.approx({"flute": 0.9, "violin": 0.1})
    assert (judgement.presence, judgement.windows) == (0.5, 2)
    even = aggregate(probabilities, np.zeros(2, np.float32), ("flute", "violin"))
    assert even.scores == pytest.approx({"flute": 0.5, "violin": 0.5})
    assert aggregate(np.zeros((0, 2)), np.zeros(0), ("flute", "violin")) == TrackJudgement({}, 0.0, 0)


def judgement(presence: float = 0.9, **scores: float) -> TrackJudgement:
    return TrackJudgement({name: scores.get(name.replace("-", "_"), 0.0) for name in CLASSES}, presence, 6)


THRESHOLDS = {name: 0.8 for name in CLASSES}


def test_a_sure_instrument_is_named():
    name = name_track(judgement(saxophone=0.95, woodwind=0.99), THRESHOLDS)
    assert (name.head, name.confidence) == ("saxophone", 0.95)


def test_an_unsure_instrument_is_named_by_its_narrowest_sure_family():
    assert name_track(judgement(saxophone=0.6, clarinet=0.3, woodwind=0.95), THRESHOLDS).head == "woodwind"
    assert name_track(judgement(saxophone=0.6, brass=0.95), THRESHOLDS).head == "brass"


def test_winds_only_when_neither_woodwinds_nor_brass_is_sure():
    unsure = judgement(trumpet=0.4, saxophone=0.4, woodwind=0.6, brass=0.6, wind=0.95)
    assert name_track(unsure, THRESHOLDS).head == "wind"
    assert name_track(judgement(trumpet=0.5, brass=0.9, wind=0.99), THRESHOLDS).head == "brass"
    assert name_track(judgement(flute=0.9, woodwind=0.95, wind=0.99), THRESHOLDS).head == "flute"


def test_nothing_is_named_below_every_threshold_or_without_presence():
    assert name_track(judgement(saxophone=0.7, woodwind=0.7), THRESHOLDS) is None
    assert name_track(judgement(presence=0.3, saxophone=0.99), THRESHOLDS) is None
    assert name_track(judgement(saxophone=0.99), {**THRESHOLDS, "saxophone": 2.0}) is None


def fake_classifier(tmp_path, hot: str) -> SoundClassifier:
    """A network with no convolutions whose output says `hot` (and its presence) whatever it hears."""
    path = tmp_path / "zapada-track-classifier-1.npz"
    hidden = len(CLASSES) + 1
    output_bias = np.full(hidden, -8.0, np.float32)
    output_bias[CLASSES.index(hot)] = 8.0
    output_bias[-1] = 8.0
    np.savez(path, classes=np.array(CLASSES), thresholds=np.full(len(CLASSES), 0.9, np.float32),
             hidden_weight=np.zeros((2 * MEL_BANDS, hidden), np.float32), hidden_bias=np.zeros(hidden, np.float32),
             output_weight=np.zeros((hidden, hidden), np.float32), output_bias=output_bias)
    return SoundClassifier.from_file(path, CLASSES)


def test_a_track_is_judged_from_its_windows(tmp_path):
    classifier = fake_classifier(tmp_path, "organ")
    times = np.arange(3 * WINDOW_SAMPLES) / SAMPLE_RATE
    result = judge_track(classifier, (0.1 * np.sin(2 * np.pi * 220 * times)).astype(np.float32))
    assert result.windows == 3 and result.presence == pytest.approx(1.0, abs=1e-3)
    assert result.scores["organ"] == pytest.approx(1.0, abs=1e-3) and result.scores["piano"] < 1e-3
    assert name_track(result, track_classifier.class_thresholds(classifier)).head == "organ"
    assert judge_track(classifier, np.zeros(SAMPLE_RATE, np.float32)).windows == 0


def test_the_classifier_is_the_manifest_model_downloaded_on_demand(monkeypatch, tmp_path):
    model = load_models()[track_classifier.MODEL_ID]
    assert model.is_on_demand and model.license == "GPL-3.0-or-later"
    weights = tmp_path / model.files[0].name
    fake_classifier(tmp_path, "violin")
    asked = []

    def ensure(files, directory):
        asked.append([model_file.name for model_file in files])
        return [weights]

    monkeypatch.setattr(track_classifier, "ensure_model_files", ensure)
    track_classifier.load_classifier.cache_clear()
    try:
        assert track_classifier.load_classifier().classes == CLASSES
        assert asked == [[weights.name]]
    finally:
        track_classifier.load_classifier.cache_clear()


def test_a_classifier_that_cannot_be_downloaded_raises_its_code(monkeypatch):
    def fail(files, directory):
        raise CodedError("model-download", "offline", name="x", url="y")

    monkeypatch.setattr(track_classifier, "ensure_model_files", fail)
    track_classifier.load_classifier.cache_clear()
    try:
        with pytest.raises(CodedError) as raised:
            track_classifier.load_classifier()
        assert raised.value.info.code == "model-download"
    finally:
        track_classifier.load_classifier.cache_clear()


def import_engine():
    engine_dir = str(Path(__file__).resolve().parents[1] / "engines" / "separation")
    if engine_dir not in sys.path:
        sys.path.insert(0, engine_dir)
    import track_names

    return track_names


def test_the_engine_names_every_saved_head(monkeypatch, tmp_path):
    track_names = import_engine()
    classifier = fake_classifier(tmp_path, "saxophone")
    monkeypatch.setattr(track_names, "load_classifier", lambda: classifier)
    times = np.arange(2 * WINDOW_SAMPLES) / SAMPLE_RATE
    soundfile.write(str(tmp_path / "wind.flac"), (0.1 * np.sin(2 * np.pi * 330 * times)).astype(np.float32),
                    SAMPLE_RATE)
    soundfile.write(str(tmp_path / "quiet.flac"), np.zeros(SAMPLE_RATE, np.float32), SAMPLE_RATE)
    naming = track_names.name_tracks({"other/wind": tmp_path / "wind.flac", "other/organ": tmp_path / "quiet.flac"})
    assert naming["model"] == "zapada-track-classifier-1.npz" and "error" not in naming
    assert naming["tracks"]["other/wind"]["name"]["head"] == "saxophone"
    assert naming["tracks"]["other/organ"] == {"scores": {}, "presence": 0.0, "windows": 0}


def test_without_the_model_the_separation_goes_on_with_the_error_code(monkeypatch, tmp_path):
    track_names = import_engine()

    def fail():
        raise CodedError("model-download", "offline", name="zapada-track-classifier-1.npz", url="https://example")

    monkeypatch.setattr(track_names, "load_classifier", fail)
    naming = track_names.name_tracks({"other/wind": tmp_path / "wind.flac"})
    assert naming == {"model": "zapada-track-classifier-1.npz", "error": "model-download", "tracks": {}}
