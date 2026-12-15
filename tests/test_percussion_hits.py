"""Percussion hits: each named sound in its lane, the unnamed ones grouped into numbered lanes (never dropped), each
hit with its intensity; and the classifier, run in numpy, hears like the network it was trained as."""
import numpy as np
import pytest
from fixtures.fake_percussion_classifier import SpectrumClassifier

from zapada.app.tasks.error_messages import MESSAGES
from zapada.errors import CodedError
from zapada.instruments import percussion_sounds
from zapada.instruments.percussion_sounds import lane_of_note
from zapada.runtime.model_downloads import load_models
from zapada.transcription import percussion_classifier, percussion_hits
from zapada.transcription.percussion_classifier import SoundClassifier, SoundJudgement
from zapada.transcription.percussion_hits import (
    PercussionHit,
    hits_to_notes,
    merge_same_lane_hits,
    transcribe_percussion,
    velocities_of,
)

RATE = 44100


def decaying(frequency: float, seconds: float, decay: float) -> np.ndarray:
    t = np.arange(int(seconds * RATE)) / RATE
    return np.sin(2 * np.pi * frequency * t) * np.exp(-t / decay)


def noise_burst(seconds: float, decay: float, seed: int) -> np.ndarray:
    t = np.arange(int(seconds * RATE)) / RATE
    burst = np.random.default_rng(seed).normal(0, 1, len(t)) * np.exp(-t / decay)
    return np.diff(burst, prepend=0.0) * 0.5


def pattern(sounds: dict[str, tuple[np.ndarray, list[float], float]], seconds: float) -> np.ndarray:
    track = np.zeros(int(seconds * RATE))
    for sound, starts, gain in sounds.values():
        for start in starts:
            first = int(start * RATE)
            track[first:first + len(sound)] += gain * sound[:len(track) - first]
    return track.astype(np.float32)


NOBODY_KNOWS = SpectrumClassifier()


def three_sounds() -> tuple[np.ndarray, dict[str, list[float]]]:
    """A low drum, a bright click (twice as often) and a mid tone, each on its own times."""
    drum = [1.5 + index for index in range(10)]
    click = sorted([1.0 + index for index in range(10)] + [1.25 + index for index in range(10)])
    tone = [1.75 + index for index in range(10)]
    track = pattern({"drum": (decaying(90, 0.3, 0.08), drum, 0.6),
                     "click": (noise_burst(0.1, 0.008, 1), click, 0.4),
                     "tone": (decaying(1500, 0.2, 0.05), tone, 0.3)}, 12.0)
    return track, {"drum": drum, "click": click, "tone": tone}


def test_unnamed_sounds_each_get_a_numbered_lane_with_their_hits():
    track, truth = three_sounds()
    counted: list[tuple[int, int]] = []
    result = transcribe_percussion(track, RATE, NOBODY_KNOWS, lambda done, total: counted.append((done, total)))
    assert sorted(result.lanes.values()) == sorted(len(starts) for starts in truth.values())
    assert set(result.lanes) == {"percussion-1", "percussion-2", "percussion-3"}
    assert result.lanes["percussion-1"] == 20  # the lane with most hits is number 1
    assert counted == [(40, 40)]
    by_lane: dict[str, list[float]] = {}
    for hit in result.hits:
        by_lane.setdefault(lane_of_note(hit.note).id, []).append(hit.start)
    for starts in truth.values():
        assert any(len(found) == len(starts) and np.allclose(found, starts, atol=0.02) for found in by_lane.values())


def test_a_named_sound_takes_its_lane_and_the_rest_stay_numbered():
    track, _truth = three_sounds()

    def names_the_lowest(spectrum: np.ndarray) -> str | None:
        return "kick" if spectrum[:12].mean() > spectrum[24:].mean() else None  # most of what starts is low

    result = transcribe_percussion(track, RATE, SpectrumClassifier(names_the_lowest))
    assert result.lanes.get("kick") == 10
    assert sorted(lane for lane in result.lanes if lane != "kick") == ["percussion-1", "percussion-2"]


def test_silence_and_a_lonely_hit_give_no_lanes():
    assert transcribe_percussion(np.zeros(RATE * 3, np.float32), RATE, NOBODY_KNOWS).hits == []
    lonely = pattern({"drum": (decaying(90, 0.3, 0.08), [1.0], 0.5)}, 3.0)
    assert transcribe_percussion(lonely, RATE, NOBODY_KNOWS).hits == []


def test_another_sample_rate_is_resampled():
    track, truth = three_sounds()
    import librosa

    low_rate = librosa.resample(track, orig_sr=RATE, target_sr=22050)
    result = transcribe_percussion(low_rate, 22050, NOBODY_KNOWS)
    assert sorted(result.lanes.values())[-3:] == sorted(len(starts) for starts in truth.values())


def test_the_strong_hits_are_worth_100_and_softer_ones_less():
    velocities = velocities_of(np.array([1.0, 1.0, 1.0, 0.5, 0.1]))
    assert velocities[0] == 100 and velocities[3] < velocities[0] and velocities[4] < velocities[3]
    assert velocities.min() >= 1 and velocities.max() <= 127


def test_two_hits_of_one_lane_closer_than_the_window_are_one_the_strongest():
    hits = [PercussionHit(1.0, 63, 70), PercussionHit(1.02, 64, 90), PercussionHit(1.0, 56, 80),
            PercussionHit(1.2, 63, 60)]
    merged = merge_same_lane_hits(hits)
    assert [(hit.start, hit.note) for hit in merged] == [(1.0, 56), (1.02, 64), (1.2, 63)]


def test_each_hit_lasts_until_the_next_of_its_lane_at_most():
    notes = hits_to_notes([PercussionHit(1.0, 63, 80), PercussionHit(1.05, 63, 80), PercussionHit(1.0, 56, 80)])
    by_start = {(note["start"], note["pitch"]): note["end"] for note in notes}
    assert by_start[(1.0, 63)] == pytest.approx(1.05) and by_start[(1.05, 63)] == pytest.approx(1.15)
    assert by_start[(1.0, 56)] == pytest.approx(1.1)
    assert [note["hand"] for note in notes] == [None, None, None]


def test_past_the_unnamed_lanes_the_groups_join_and_none_is_dropped(monkeypatch):
    """With room for 2 unnamed lanes, the 3 sounds make 2 lanes with every hit."""
    monkeypatch.setattr(percussion_sounds, "UNKNOWN_LANE_COUNT", 2)
    track, truth = three_sounds()
    result = transcribe_percussion(track, RATE, NOBODY_KNOWS)
    assert set(result.lanes) == {"percussion-1", "percussion-2"}
    assert sum(result.lanes.values()) == sum(len(starts) for starts in truth.values())


def test_a_small_unnamed_group_joins_the_most_alike_lane():
    embeddings = np.array([[1.0, 0, 0]] * 5 + [[0, 1.0, 0]] * 4 + [[0, 0.3, 1.0]] * 2, np.float32)
    groups = percussion_hits.group_onsets(embeddings, np.ones(len(embeddings)))
    assert len(set(groups)) == 3
    rows = np.arange(len(embeddings))
    lanes = percussion_hits.unknown_lanes(rows, groups, embeddings, len(rows))
    assert [list(lane) for lane in lanes] == [[5, 6, 7, 8, 9, 10], [0, 1, 2, 3, 4]]
    assert percussion_hits.unknown_lanes(rows[9:], groups[9:], embeddings, 2) == []
    # Out of 150 percussion onsets, 3 % is 4.5 hits: the groups of 4 and 2 join the one of 5.
    assert [list(lane) for lane in percussion_hits.unknown_lanes(rows, groups, embeddings, 150)] == [list(rows)]


def test_the_classifier_hears_like_the_network_it_was_trained_as(tmp_path):
    """The numpy forward (3x3 convolutions, 2x2 pooling, maximum over time, hidden layer) matches torch's."""
    torch = pytest.importorskip("torch")
    generator = torch.Generator().manual_seed(0)
    first = torch.nn.Conv2d(2, 3, 3, padding=1)
    second = torch.nn.Conv2d(3, 4, 3, padding=1)
    hidden = torch.nn.Linear(4 * 3, 5)
    output = torch.nn.Linear(5, 3)
    for layer in (first, second, hidden, output):
        for parameter in layer.parameters():
            parameter.data = torch.randn(parameter.shape, generator=generator)
    patches = torch.rand((4, 2, 6, 7), generator=generator)
    with torch.no_grad():
        features = torch.relu(second(torch.nn.functional.max_pool2d(torch.relu(first(patches)), 2))).amax(dim=3)
        embeddings = torch.relu(hidden(features.flatten(1)))
        expected = torch.sigmoid(output(embeddings)).numpy()
    path = tmp_path / "classifier.npz"
    np.savez(path, classes=np.array(["kick", "snare"]), thresholds=np.array([0.5, 2.0], np.float32),
             conv0_weight=first.weight.detach().numpy(), conv0_bias=first.bias.detach().numpy(),
             conv1_weight=second.weight.detach().numpy(), conv1_bias=second.bias.detach().numpy(),
             hidden_weight=hidden.weight.detach().numpy().T, hidden_bias=hidden.bias.detach().numpy(),
             output_weight=output.weight.detach().numpy().T, output_bias=output.bias.detach().numpy())
    classifier = SoundClassifier.from_file(path)
    judgement = classifier.judge(patches.numpy())
    assert np.allclose(judgement.probabilities, expected[:, :2], atol=1e-5)
    assert np.allclose(judgement.presence, expected[:, 2], atol=1e-5)
    assert np.allclose(judgement.embeddings, embeddings.numpy(), atol=1e-5)
    named = classifier.names(np.array([[0.6, 0.99], [0.4, 0.1]], np.float32))
    assert named.tolist() == [[True, False], [False, False]]  # snare never reached its precision: never named
    assert classifier.judge(patches.numpy()[:0]).probabilities.shape == (0, 2)


def test_a_classifier_with_a_class_out_of_the_table_is_refused(tmp_path):
    path = tmp_path / "classifier.npz"
    np.savez(path, classes=np.array(["kick", "didgeridoo"]), thresholds=np.zeros(2, np.float32),
             hidden_weight=np.zeros((2, 2), np.float32), hidden_bias=np.zeros(2, np.float32),
             output_weight=np.zeros((2, 3), np.float32), output_bias=np.zeros(3, np.float32))
    with pytest.raises(ValueError, match="didgeridoo"):
        SoundClassifier.from_file(path)


def test_a_group_of_unnamed_onsets_takes_the_class_most_of_it_leans_to():
    leaning = np.array([[0.5, 0.1], [0.4, 0.2], [0.45, 0.3], [0.2, 0.3]], np.float32)
    assert percussion_hits.lane_class(leaning) == 0
    split = np.array([[0.5, 0.1], [0.1, 0.5], [0.45, 0.3], [0.2, 0.4]], np.float32)
    assert percussion_hits.lane_class(split) is None  # half the onsets lean the other way
    unsure = np.array([[0.2, 0.1], [0.25, 0.1]], np.float32)
    assert percussion_hits.lane_class(unsure) is None


def test_a_group_names_its_onsets_keeps_a_sure_second_sound_and_drops_a_stray_name():
    """8 alike onsets lean to kick (none alone reaches its threshold) and 3 of them are surely a snare too; 3 other
    alike onsets lean to nothing, and the one that alone is a cowbell is a stray: they make an unnamed lane."""
    empty = np.zeros((1, 1), np.float32), np.zeros(1, np.float32)
    classifier = SoundClassifier(("kick", "snare", "cowbell"), np.full(3, 0.5, np.float32), (), empty, empty)
    probabilities = np.array([[0.4, 0.05, 0.05]] * 5 + [[0.4, 0.95, 0.05]] * 3
                             + [[0.05, 0.05, 0.6], [0.1, 0.05, 0.05], [0.05, 0.1, 0.05]], np.float32)
    embeddings = np.array([[1.0, 0, 0]] * 8 + [[0, 0, 1.0]] * 3, np.float32)
    judgement = SoundJudgement(probabilities, np.ones(11, np.float32), embeddings)
    named, unnamed = percussion_hits.name_onsets(classifier, judgement, np.ones(11))
    assert list(np.flatnonzero(named[:, 0])) == list(range(8))
    assert list(np.flatnonzero(named[:, 1])) == [5, 6, 7]
    assert not named[:, 2].any()
    assert [list(lane) for lane in unnamed] == [[8, 9, 10]]


def family_column(classes: tuple[str, ...], family_id: str) -> int:
    families = [family.id for family in percussion_sounds.load_families()]
    return len(classes) + families.index(family_id)


def test_a_group_unsure_of_its_instrument_but_sure_of_its_family_is_named_by_the_family():
    """6 alike onsets split between cowbell and agogo (neither sure, both together sure): a "Cowbell or agogo" lane;
    6 others surely a snare keep their name."""
    empty = np.zeros((1, 1), np.float32), np.zeros(1, np.float32)
    classes = ("cowbell", "agogo", "snare")
    classifier = SoundClassifier(classes, np.full(3, 0.5, np.float32), (), empty, empty)
    probabilities = np.array([[0.5, 0.4, 0.0]] * 4 + [[0.35, 0.55, 0.0]] * 2 + [[0.0, 0.0, 0.95]] * 6, np.float32)
    embeddings = np.array([[1.0, 0, 0]] * 6 + [[0, 0, 1.0]] * 6, np.float32)
    named, unnamed = percussion_hits.name_onsets(classifier, SoundJudgement(probabilities, np.ones(12, np.float32),
                                                                             embeddings), np.ones(12))
    bells = family_column(classes, "cowbell-agogo")
    assert list(np.flatnonzero(named[:, bells])) == list(range(6))
    assert not named[:, :2].any() and list(np.flatnonzero(named[:, 2])) == list(range(6, 12))
    assert unnamed == []


def test_a_lane_of_a_class_joins_its_family_lane_only_when_they_sound_alike():
    classes = ("shaker", "cabasa", "tambourine", "snare")
    members = percussion_hits.family_members(classes)
    shakers = family_column(classes, "shakers")
    named = np.zeros((12, len(classes) + members.shape[1]), dtype=bool)
    named[0:4, shakers] = True
    named[4:8, 0] = True   # a shaker lane that sounds like the family lane
    named[8:12, 2] = True  # a tambourine lane that sounds different
    embeddings = np.array([[1.0, 0.1, 0]] * 4 + [[1.0, 0, 0.1]] * 4 + [[0, 0, 1.0]] * 4, np.float32)
    percussion_hits.join_family_lanes(named, members, embeddings)
    assert list(np.flatnonzero(named[:, shakers])) == list(range(8))
    assert not named[:, 0].any() and list(np.flatnonzero(named[:, 2])) == list(range(8, 12))


def test_a_small_unsure_lane_joins_an_alike_lane_of_its_family_or_loses_its_name():
    """Out of 100 percussion onsets, an agogo lane of 2 unsure hits joins the alike cowbell lane (same family) and a
    snare lane of 2 unsure hits, alike to the cowbell too, loses its name; a sure small lane stays."""
    classes = ("cowbell", "agogo", "snare", "triangle")
    members = percussion_hits.family_members(classes)
    probabilities = np.zeros((16, 4), np.float32)
    named = np.zeros((16, len(classes) + members.shape[1]), dtype=bool)
    named[0:10, 0], probabilities[0:10, 0] = True, 0.9
    named[10:12, 1], probabilities[10:12, 1] = True, 0.6
    named[12:14, 2], probabilities[12:14, 2] = True, 0.6
    named[14:16, 3], probabilities[14:16, 3] = True, 0.95
    embeddings = np.array([[1.0, 0, 0]] * 14 + [[0, 1.0, 0]] * 2, np.float32)
    percussion_hits.merge_small_lanes(named, probabilities, members, embeddings, 100)
    assert list(np.flatnonzero(named[:, 0])) == list(range(12))
    assert not named[:, 1].any() and not named[:, 2].any()
    assert list(np.flatnonzero(named[:, 3])) == [14, 15]


def test_the_classifier_is_the_manifest_model_downloaded_and_verified(monkeypatch, tmp_path):
    path = tmp_path / "weights.npz"
    np.savez(path, classes=np.array(["kick"]), thresholds=np.full(1, 0.5, np.float32),
             hidden_weight=np.zeros((2, 2), np.float32), hidden_bias=np.zeros(2, np.float32),
             output_weight=np.zeros((2, 2), np.float32), output_bias=np.zeros(2, np.float32))
    asked = []

    def ensure(files, directory):
        asked.append([model_file.name for model_file in files])
        return [path]

    monkeypatch.setattr(percussion_classifier, "ensure_model_files", ensure)
    percussion_classifier.load_classifier.cache_clear()
    try:
        assert percussion_classifier.load_classifier().classes == ("kick",)
        assert asked == [[model_file.name for model_file in load_models()[percussion_classifier.MODEL_ID].files]]
    finally:
        percussion_classifier.load_classifier.cache_clear()


def test_a_classifier_that_cannot_be_downloaded_fails_the_step_with_its_code(monkeypatch):
    def unreachable(files, directory):
        raise CodedError("model-download", "no network", name=files[0].name, url=files[0].urls[0])

    monkeypatch.setattr(percussion_classifier, "ensure_model_files", unreachable)
    percussion_classifier.load_classifier.cache_clear()
    try:
        with pytest.raises(CodedError) as raised:
            percussion_classifier.load_classifier()
        assert raised.value.info.code == "model-download" and "model-download" in MESSAGES
    finally:
        percussion_classifier.load_classifier.cache_clear()


def test_beside_the_kit_a_hit_on_a_kit_hit_stays_only_if_surely_named_and_a_lane_needs_enough_hits():
    """40 kit hits on the beats. A cowbell lane: 10 hits between the beats and 4 on them, 2 of those surely a cowbell.
    An unnamed lane: 10 hits on the beats (the kit heard again). A shaker lane: 5 hits, too few to be real."""
    kit = {"kick": np.arange(40) * 0.5}
    between = [PercussionHit(0.25 + 0.5 * beat, 56, 90, 0.6) for beat in range(10)]
    on_beats = [PercussionHit(10.0 + 0.5 * beat, 56, 90, confidence) for beat, confidence
                in enumerate((0.95, 0.85, 0.5, 0.3))]
    unnamed = [PercussionHit(0.5 * beat, percussion_sounds.unknown_lane_note(1), 80) for beat in range(1, 11)]
    shaker = [PercussionHit(1.1 + beat, 70, 60, 0.9) for beat in range(5)]
    hits = sorted(between + on_beats + unnamed + shaker, key=lambda hit: hit.start)
    result = percussion_hits.percussion_beside_kit(percussion_hits.PercussionLanes(hits, {}), kit)
    assert result.lanes == {"cowbell": 12}
    assert [hit.start for hit in result.hits if hit.start >= 10.0] == [10.0, 10.5]
