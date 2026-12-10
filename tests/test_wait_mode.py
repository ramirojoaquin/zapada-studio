"""Wait mode: chords, stopping, comparing with extra notes, hand, transposition, loop and accompaniment."""
import numpy as np

from zapada.app.viewers.note_index import HAND_LEFT, HAND_RIGHT
from zapada.app.work.wait_mode import AccompanimentScheduler, HandChoice, PressKind, WaitTracker, build_chords


def arreglos(note_rows):
    """(start, pitch, hand) -> arrays sorted by start like the ones of the note index."""
    note_rows = sorted(note_rows)
    return (np.array([n[0] for n in note_rows]), np.array([n[0] + 0.5 for n in note_rows]),
            np.array([n[1] for n in note_rows], dtype=np.int16), np.full(len(note_rows), 90, dtype=np.int16),
            np.array([n[2] for n in note_rows], dtype=np.int8))


NOTAS = [(1.0, 60, HAND_RIGHT), (1.02, 64, HAND_RIGHT), (1.0, 48, HAND_LEFT), (2.0, 62, HAND_RIGHT),
         (2.5, 50, HAND_LEFT), (3.0, 65, HAND_RIGHT)]


def acordes(mano):
    inicios, _fines, alturas, _vel, hands = arreglos(NOTAS)
    return build_chords(inicios, alturas, hands, mano)


def test_groups_close_notes_into_a_chord():
    right = acordes(HandChoice.RIGHT)
    assert [(c.time, c.pitches) for c in right] == [(1.0, (60, 64)), (2.0, (62,)), (3.0, (65,))]
    assert right[0].hand == HAND_RIGHT


def test_filters_by_hand():
    assert [c.pitches for c in acordes(HandChoice.LEFT)] == [(48,), (50,)]
    assert next(c.pitches for c in acordes(HandChoice.BOTH)) == (48, 60, 64)


def tracker(mano=HandChoice.RIGHT):
    wait_tracker = WaitTracker()
    wait_tracker.set_chords(acordes(mano))
    return wait_tracker


def test_stops_at_the_chord_and_waits_in_any_order():
    wait_tracker = tracker()
    assert wait_tracker.advance_to(0.5) is None
    assert wait_tracker.advance_to(1.03).time == 1.0
    assert wait_tracker.next_stop_time() == 1.0
    assert wait_tracker.press(64).kind == PressKind.HIT
    result = wait_tracker.press(60)
    assert result.is_chord_done and not result.is_pass_done
    assert wait_tracker.waiting is None
    assert wait_tracker.advance_to(1.5) is None
    assert wait_tracker.advance_to(2.01).pitches == (62,)


def test_an_extra_note_counts_as_a_mistake_and_does_not_advance():
    wait_tracker = tracker()
    wait_tracker.advance_to(1.0)
    assert wait_tracker.press(61).kind == PressKind.WRONG
    assert wait_tracker.press(60).kind == PressKind.HIT
    assert wait_tracker.press(60).kind == PressKind.IDLE
    assert wait_tracker.waiting is not None
    assert wait_tracker.expected_pitches() == {64: HAND_RIGHT}
    assert wait_tracker.press(64).is_chord_done
    right = wait_tracker.stats.hand(HAND_RIGHT)
    assert (right.hits, right.wrong) == (2, 1)
    assert round(right.accuracy) == 67


def test_without_waiting_the_keys_do_not_count():
    wait_tracker = tracker()
    assert wait_tracker.press(60).kind == PressKind.IDLE
    assert wait_tracker.stats.is_empty()


def test_transposition_the_expected_pitch_is_the_shown_one():
    wait_tracker = tracker()
    wait_tracker.set_transpose(2)
    wait_tracker.advance_to(2.0)
    assert wait_tracker.expected_pitches() == {64: HAND_RIGHT}
    assert wait_tracker.press(62).kind == PressKind.WRONG
    assert wait_tracker.press(64).is_chord_done


def test_the_loop_going_back_places_the_cursor_and_closes_the_pass():
    wait_tracker = tracker()
    wait_tracker.set_bounds((1.9, 3.5))
    assert wait_tracker.advance_to(1.9) is None
    assert wait_tracker.advance_to(2.0).pitches == (62,)
    assert wait_tracker.press(62).is_chord_done
    assert wait_tracker.advance_to(3.0).pitches == (65,)
    final = wait_tracker.press(65)
    assert final.is_pass_done
    assert wait_tracker.last_pass.total().hits == 2
    assert wait_tracker.pass_stats.is_empty()
    assert wait_tracker.advance_to(3.4) is None
    assert wait_tracker.advance_to(1.95) is None
    assert wait_tracker.advance_to(2.0).pitches == (62,)


def test_a_manual_jump_cancels_the_wait():
    wait_tracker = tracker()
    wait_tracker.advance_to(1.0)
    assert wait_tracker.advance_to(2.6) is None
    assert wait_tracker.waiting is None
    assert wait_tracker.advance_to(3.0).pitches == (65,)


def test_restart_statistics():
    wait_tracker = tracker()
    wait_tracker.advance_to(1.0)
    wait_tracker.press(61)
    wait_tracker.reset_stats()
    assert wait_tracker.stats.is_empty() and wait_tracker.last_pass is None


def planificador(mano=HandChoice.RIGHT):
    inicios, fines, alturas, vel, hands = arreglos(NOTAS)
    return AccompanimentScheduler(inicios, fines, alturas, vel, hands, mano)


def test_the_accompaniment_sends_only_the_other_hand_transposed():
    plan = planificador()
    assert plan.advance(0.0, True, 3) == []
    plan.advance(0.8, True, 3)
    events = plan.advance(1.2, True, 3)
    assert [(e.is_on, e.pitch) for e in events] == [(True, 51)]
    events = plan.advance(1.6, True, 3)
    assert [(e.is_on, e.pitch) for e in events] == [(False, 51)]
    plan.advance(2.2, True, 3)
    assert [(e.is_on, e.pitch) for e in plan.advance(2.6, True, 3)] == [(True, 53)]


def test_the_accompaniment_pause_turns_off_and_does_not_repeat_notes():
    plan = planificador()
    plan.advance(0.5, True, 0)
    plan.advance(1.2, True, 0)
    assert [(e.is_on, e.pitch) for e in plan.advance(1.2, False, 0)] == [(False, 48)]
    assert plan.advance(1.3, True, 0) == []


def test_the_accompaniment_waits_at_the_chord_until_it_resumes():
    inicios, fines, alturas, vel, hands = arreglos([(1.0, 60, HAND_RIGHT), (2.0, 48, HAND_LEFT)])
    plan = AccompanimentScheduler(inicios, fines, alturas, vel, hands, HandChoice.RIGHT)
    plan.advance(1.5, True, 0)
    assert plan.advance(2.05, True, 0, cap=2.0) == []
    plan.advance(2.0, False, 0)
    assert [(e.is_on, e.pitch) for e in plan.advance(2.01, True, 0)] == [(True, 48)]


def test_the_accompaniment_is_empty_with_both_hands():
    assert not planificador(HandChoice.BOTH).has_notes()
