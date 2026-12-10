"""Score per chord of the wait mode: the gap between notes against the tolerance, the mistakes and the streak."""
from test_wait_mode import tracker

from zapada.app.viewers.note_index import HAND_RIGHT
from zapada.app.work.wait_mode import DEFAULT_TOLERANCE_SECONDS, MAX_TOLERANCE_SECONDS, MIN_TOLERANCE_SECONDS


def tocar_acorde(wait_tracker, at, separation):
    wait_tracker.advance_to(at)
    wait_tracker.press(60, 10.0)
    return wait_tracker.press(64, 10.0 + separation)


def test_a_chord_within_the_tolerance_adds_a_good_chord():
    wait_tracker = tracker()
    assert tocar_acorde(wait_tracker, 1.0, 0.02).is_chord_ok
    right = wait_tracker.stats.hand(HAND_RIGHT)
    assert (right.chords_ok, right.chords_total) == (1, 1)
    assert right.chord_accuracy == 100.0


def test_a_chord_with_notes_too_far_apart_counts_but_is_not_good():
    wait_tracker = tracker()
    assert not tocar_acorde(wait_tracker, 1.0, 0.08).is_chord_ok
    right = wait_tracker.stats.hand(HAND_RIGHT)
    assert (right.chords_ok, right.chords_total) == (0, 1)


def test_a_wider_tolerance_accepts_the_same_gap():
    wait_tracker = tracker()
    wait_tracker.set_tolerance(0.1)
    assert tocar_acorde(wait_tracker, 1.0, 0.08).is_chord_ok


def test_the_tolerance_is_clamped_and_starts_at_the_default():
    wait_tracker = tracker()
    assert wait_tracker.tolerance_seconds == DEFAULT_TOLERANCE_SECONDS
    wait_tracker.set_tolerance(5.0)
    assert wait_tracker.tolerance_seconds == MAX_TOLERANCE_SECONDS
    wait_tracker.set_tolerance(0.0)
    assert wait_tracker.tolerance_seconds == MIN_TOLERANCE_SECONDS


def test_an_extra_note_spoils_the_chord():
    wait_tracker = tracker()
    wait_tracker.advance_to(1.0)
    wait_tracker.press(61, 10.0)
    wait_tracker.press(60, 10.0)
    assert not wait_tracker.press(64, 10.0).is_chord_ok


def test_streak_of_good_chords_and_best_streak():
    wait_tracker = tracker()
    assert tocar_acorde(wait_tracker, 1.0, 0.0).is_chord_ok
    wait_tracker.advance_to(2.0)
    assert wait_tracker.press(62, 11.0).is_chord_ok
    assert wait_tracker.streak == 2
    wait_tracker.advance_to(3.0)
    wait_tracker.press(70, 12.0)
    assert not wait_tracker.press(65, 12.0).is_chord_ok
    assert (wait_tracker.streak, wait_tracker.best_streak) == (0, 2)
    wait_tracker.reset_stats()
    assert (wait_tracker.streak, wait_tracker.best_streak) == (0, 0)
