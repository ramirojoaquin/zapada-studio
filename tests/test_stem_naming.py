"""Tests of what the classifier hears in the 6 first-pass tracks (zapada.separation.stem_naming), with the scores
measured on a real work and generated ones."""
from zapada.separation import stem_naming as sn
from zapada.separation.track_classifier import CLASSES, INSTRUMENTS


def make_track(scores, name=None, confidence=0.7, presence=0.95, windows=24):
    track = {"scores": {label: float(scores.get(label, 0.0)) for label in CLASSES}, "presence": presence,
             "windows": windows}
    if name:
        track["name"] = {"head": name, "confidence": confidence}
    return track


def test_a_bass_track_heard_as_a_double_bass_suggests_it_and_agrees():
    judged = sn.judge_stem("bass", make_track({"bowed_strings": 0.66, "double-bass": 0.64, "keys": 0.25, "bass": 0.03},
                                              name="double-bass", confidence=0.644))
    assert judged["suggestion"] == {"head": "double-bass", "confidence": 0.644}
    assert judged["verdict"] == sn.VERDICT_REFINES
    assert judged["agrees"] is True
    assert [label["head"] for label in judged["top"]] == ["bowed_strings", "double-bass", "keys"]


def test_a_confident_name_below_the_threshold_is_no_suggestion():
    judged = sn.judge_stem("bass", make_track({"double-bass": 0.5}, name="double-bass", confidence=0.5))
    assert "suggestion" not in judged


def test_a_piano_track_heard_as_keyboards_and_piano_agrees_without_suggesting():
    judged = sn.judge_stem("piano", make_track({"keys": 0.54, "piano": 0.31}))
    assert judged["agrees"] is True
    assert "suggestion" not in judged


def test_a_track_heard_as_another_family_disagrees_and_is_doubtful():
    naming = {"tracks": {"mix/bass": sn.judge_stem("bass", make_track({"wind": 0.9}, name="wind", confidence=0.9))}}
    assert naming["tracks"]["mix/bass"]["verdict"] == sn.VERDICT_DISAGREES
    assert naming["tracks"]["mix/bass"]["agrees"] is False
    assert sn.doubtful_head("bass", naming) == "wind"
    assert sn.suggested_head("bass", naming) is None


def test_a_track_that_hardly_sounds_is_not_judged():
    judged = sn.judge_stem("guitar", make_track({"wind": 0.87}, name="wind", confidence=0.87, windows=1))
    assert judged["agrees"] is None
    assert "suggestion" not in judged


def test_tracks_without_an_instrument_have_no_expectation():
    for stem in ("vocals", "drums", "other"):
        judged = sn.judge_stem(stem, make_track({"bowed_strings": 0.37}, name="bowed_strings", confidence=0.8))
        assert judged["agrees"] is None and "suggestion" not in judged
        assert len(judged["top"]) == sn.TOP_COUNT


def test_a_track_of_an_older_format_is_kept_as_it_is():
    assert sn.judge_stem("bass", {"presence": 1.0}) == {"presence": 1.0}


def test_suggested_head_is_read_from_the_stored_naming():
    naming = sn.judge_stems({"model": "m", "tracks": {
        "mix/bass": make_track({"double-bass": 0.64}, name="double-bass", confidence=0.644),
        "mix/piano": make_track({"piano": 0.3})}})
    assert sn.suggested_head("bass", naming) == "double-bass"
    assert sn.suggested_head("piano", naming) is None
    assert sn.suggested_head("bass", None) is None
    assert set(INSTRUMENTS) >= {"double-bass", "piano"}
