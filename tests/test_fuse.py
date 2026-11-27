import pytest

from piano_lab import fuse


def note(pitch, start, end, velocity=None):
    return {"pitch": pitch, "start": start, "end": end, "velocity": velocity, "hand": None}


def synthetic_pair(offset=0.07):
    video = [note(60 + i % 12, 1.0 + i * 0.4, 1.3 + i * 0.4) for i in range(30)]
    audio = [note(n["pitch"], n["start"] + offset, n["end"] + offset, 50 + i) for i, n in enumerate(video)]
    return video, audio


def test_offset_is_recovered():
    video, audio = synthetic_pair(0.07)
    assert fuse.estimate_audio_offset(video, audio) == pytest.approx(0.07, abs=0.006)


def test_match_is_one_to_one_and_same_pitch():
    video = [note(60, 1.0, 1.2), note(60, 1.05, 1.2), note(62, 1.0, 1.2)]
    audio = [note(60, 1.0, 1.2, 70), note(64, 1.0, 1.2, 70)]
    pairs = fuse.match_notes(video, audio, 0.0, 0.1)
    assert len(pairs) == 1 and video[pairs[0][0]]["pitch"] == audio[pairs[0][1]]["pitch"]


def test_fusion_takes_audio_timing_and_velocity_when_matched():
    video, audio = synthetic_pair()
    fused, pedal, summary = fuse.fuse_notes(video, audio, [{"start": 0.0, "end": 1.0}], 0.07)
    assert len(fused) == 30
    assert fused[0]["velocity"] == 50 and fused[0]["start"] == pytest.approx(1.07, abs=1e-6)
    assert pedal == [{"start": 0.0, "end": 1.0}]


def test_unmatched_video_note_keeps_video_timing_and_median_velocity():
    video, audio = synthetic_pair()
    video.append(note(100, 20.0, 20.5))
    fused, _, _ = fuse.fuse_notes(video, audio, [], 0.07)
    extra = [n for n in fused if n["pitch"] == 100][0]
    assert extra["velocity"] is not None
    assert extra["start"] == pytest.approx(20.07, abs=0.1)


def test_audio_only_notes_are_dropped():
    video, audio = synthetic_pair()
    audio.append(note(30, 5.0, 5.5, 40))
    fused, _, _ = fuse.fuse_notes(video, audio, [], 0.07)
    assert all(n["pitch"] != 30 for n in fused)


def test_agreement_is_perfect_on_clean_data():
    video, audio = synthetic_pair()
    stats = fuse.compute_agreement(video, audio, 0.07)
    assert stats.precision == pytest.approx(1.0) and stats.recall == pytest.approx(1.0)


def test_overlaps_of_same_pitch_are_clipped():
    clipped = fuse.resolve_overlaps([note(60, 0.0, 2.0, 60), note(60, 1.0, 1.5, 60)])
    first = min(clipped, key=lambda n: n["start"])
    assert first["end"] <= 1.0


def test_fused_notes_get_hands_low_left_high_right():
    video = [note(40, 1.0, 1.3), note(76, 1.0, 1.3), note(43, 1.5, 1.8), note(79, 1.5, 1.8)]
    fused, _, _ = fuse.fuse_notes(video, [], [], 0.0)
    hands = {(n["pitch"], n["start"]): n["hand"] for n in fused}
    assert hands == {(40, 1.0): "L", (76, 1.0): "R", (43, 1.5): "L", (79, 1.5): "R"}
