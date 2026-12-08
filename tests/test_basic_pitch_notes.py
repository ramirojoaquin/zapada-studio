"""Las notas de Basic Pitch (TRN-02): las 2 pasadas sobre la salida del modelo y la unión de sus eventos por altura.
Ver docs/app.md, "Cobertura de las notas de Basic Pitch"."""
from zapada.transcription.basic_pitch_notes import (ATTACK_FRAME_THRESHOLD, FRAME_THRESHOLD, NOTE_PASSES, ONSET_THRESHOLD,
                                      OVERTONE_SEMITONES, join_overlapping_events, merge_note_passes)


def event(pitch, start, end, amplitude=0.5):
    return {"pitch": pitch, "start": start, "end": end, "amplitude": amplitude}


def test_the_attack_pass_follows_notes_further_down_without_melodia():
    assert NOTE_PASSES == ((FRAME_THRESHOLD, True), (ATTACK_FRAME_THRESHOLD, False))
    assert ATTACK_FRAME_THRESHOLD < FRAME_THRESHOLD < ONSET_THRESHOLD


def test_events_of_the_same_pitch_that_overlap_become_one():
    joined = join_overlapping_events([event(60, 1.0, 1.1, 0.4), event(60, 1.0, 1.3, 0.6), event(60, 1.2, 1.5, 0.3)])
    assert joined == [event(60, 1.0, 1.5, 0.6)]


def test_events_of_other_pitches_or_that_only_touch_stay_apart():
    events = [event(60, 1.0, 1.2), event(60, 1.2, 1.4), event(64, 1.0, 1.3), event(59, 1.1, 1.3)]
    assert join_overlapping_events(events) == [event(60, 1.0, 1.2), event(64, 1.0, 1.3), event(59, 1.1, 1.3),
                                               event(60, 1.2, 1.4)]


def test_joining_leaves_the_input_untouched_and_takes_an_empty_list():
    events = [event(60, 1.0, 1.2), event(60, 1.1, 1.5)]
    join_overlapping_events(events)
    assert events == [event(60, 1.0, 1.2), event(60, 1.1, 1.5)]
    assert join_overlapping_events([]) == []


def test_the_overtones_are_the_harmonics_2_to_6():
    assert {12, 19, 24, 28, 31} == OVERTONE_SEMITONES


def test_a_new_attack_note_an_overtone_above_a_louder_note_is_dropped():
    sustained = [event(48, 1.0, 1.6, 0.8)]
    attack = [event(60, 1.1, 1.4, 0.2), event(67, 1.2, 1.5, 0.2), event(55, 1.1, 1.4, 0.3)]
    assert merge_note_passes(sustained, attack) == [event(48, 1.0, 1.6, 0.8), event(55, 1.1, 1.4, 0.3)]


def test_an_attack_note_the_first_pass_already_has_is_kept_and_joined():
    sustained = [event(48, 1.0, 1.6, 0.8), event(60, 1.0, 1.2, 0.3)]
    attack = [event(60, 1.1, 1.5, 0.2)]
    assert merge_note_passes(sustained, attack) == [event(48, 1.0, 1.6, 0.8), event(60, 1.0, 1.5, 0.3)]


def test_an_overtone_that_is_louder_or_sounds_apart_is_kept():
    sustained = [event(48, 1.0, 1.2, 0.3)]
    attack = [event(60, 1.0, 1.3, 0.5), event(72, 1.2, 1.4, 0.1), event(60, 2.0, 2.2, 0.1)]
    assert merge_note_passes(sustained, attack) == [event(48, 1.0, 1.2, 0.3), event(60, 1.0, 1.3, 0.5),
                                                    event(60, 2.0, 2.2, 0.1)]
