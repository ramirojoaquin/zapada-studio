"""S on a child of a group end to end with real clicks on the main window, in the multitrack lane header, the docked
mixer strip and the Tracks panel: a voices child plays alone, and a percussion instrument (whose sound is inside the
drums recording) plays alone as MIDI. Proven with the gains the mix computes, not by eye."""
from __future__ import annotations

import pytest
from test_curated_tracks_e2e import controller
from test_mix_ui_e2e import click
from test_mixer_e2e import dock, open_mixer, strip
from test_multitrack_e2e import band_work, english, header, multitrack, open_percussion_work, percussion_work, window  # noqa: F401

from zapada.app.ui.controls import RestorePartButton
from zapada.audio.mix_state import TrackSource, part_term, playback_mix

pytestmark = pytest.mark.usefixtures("process_pool", "english")

CONGAS = "drums/congas"
PERCUSSION = tuple(f"drums/{lane}" for lane in ("tambourine", "cowbell", "bongos", "congas", "timbales", "claves"))


def sounding(window) -> set[str]:
    """What the player mixes now: each file and each MIDI render with a gain above 0."""
    player = controller(window)
    renders = [track for track in player.mix_track_ids()]
    gains, _, _ = playback_mix(player.mix_state(), player.track_names(), renders, player._curated_mix)
    return {name for name, gain in gains.items() if gain > 1e-9}


def assert_only_midi_of(window, track: str) -> None:
    assert sounding(window) == {part_term(track)}
    state = controller(window).mix_state()
    assert state.settings(track).is_soloed and state.settings(track).source == TrackSource.MIDI
    assert state.settings("drums").source == TrackSource.ORIGINAL and not state.settings("drums").is_soloed


def test_s_on_a_percussion_instrument_in_its_lane_plays_only_it_as_midi(qtbot, window, percussion_work):
    open_percussion_work(qtbot, window, percussion_work)
    lane = header(window, CONGAS)
    assert lane.solo_button.isEnabled() and not lane.mute_button.isEnabled()
    assert "plays this track as MIDI" in lane.solo_button.toolTip()
    assert "Its sound is inside" in lane.mute_button.toolTip()
    click(lane.solo_button)
    assert_only_midi_of(window, CONGAS)
    qtbot.waitUntil(lambda: lane.mute_button.isEnabled(), timeout=3000)
    assert "plays this track as MIDI" not in lane.solo_button.toolTip()
    click(lane.solo_button)
    assert not controller(window).mix_state().settings(CONGAS).is_soloed
    assert controller(window).mix_state().settings("drums").source == TrackSource.ORIGINAL
    assert "drums" in sounding(window)


def test_s_on_each_percussion_instrument_in_its_lane_plays_only_that_one(qtbot, window, percussion_work):
    open_percussion_work(qtbot, window, percussion_work)
    for track in PERCUSSION:
        lane = header(window, track)
        click(lane.solo_button)
        assert_only_midi_of(window, track)
        click(lane.solo_button)
        assert controller(window).mix_state().settings(track).source == TrackSource.MIDI
        controller(window).undo_mix()
        controller(window).undo_mix()
        assert controller(window).mix_state().tracks == {}


def test_s_on_a_percussion_instrument_of_the_docked_mixer_plays_only_it_as_midi(qtbot, window, percussion_work):
    open_percussion_work(qtbot, window, percussion_work)
    open_mixer(qtbot, window)
    locked = strip(window, CONGAS)
    assert locked.solo_button.isEnabled() and not locked.mute_button.isEnabled()
    click(locked.solo_button)
    assert_only_midi_of(window, CONGAS)
    assert header(window, CONGAS).solo_button.isChecked()
    assert dock(window).strips[CONGAS].mute_button.isEnabled()


def test_s_on_a_voices_child_in_its_lane_plays_only_that_voice(qtbot, window, percussion_work):
    open_percussion_work(qtbot, window, percussion_work)
    click(header(window, "lead_vocals").solo_button)
    gains = controller(window)._source_gains()
    assert gains["lead_vocals"] == 1.0
    assert all(value == 0.0 for name, value in gains.items() if name != "lead_vocals"), gains
    click(header(window, "lead_vocals").solo_button)
    click(header(window, "backing_vocals").solo_button)
    gains = controller(window)._source_gains()
    assert gains["backing_vocals"] == 1.0
    assert all(value == 0.0 for name, value in gains.items() if name != "backing_vocals"), gains


def test_the_multitrack_has_no_show_the_video_button(qtbot, window, percussion_work):
    open_percussion_work(qtbot, window, percussion_work)
    texts = {button.text() or button.toolTip() for button in window.work_view.findChildren(RestorePartButton)}
    assert texts and not any(text.startswith("Show the video") for text in texts)
    assert not hasattr(window.work_view.stage, "restore_buttons")


def test_the_listening_selector_always_says_something_after_a_child_solo(qtbot, window, percussion_work):
    """S on a percussion child makes it play as MIDI while the rest plays its recording: no single listening mode
    matches, and the selector, as a drop-down in a narrow bar, must say so instead of showing an empty box."""
    open_percussion_work(qtbot, window, percussion_work)
    listening = window.work_view.transport.listening
    listening.set_dropdown(True)
    assert listening.dropdown.text() == "Original ▾"
    click(header(window, CONGAS).solo_button)
    assert_only_midi_of(window, CONGAS)
    assert listening.dropdown.text() == "Mixed ▾" and listening.dropdown.toolTip() == "Mixed"
    listening.set_dropdown(False)
    assert [button.text() for button in listening._group.buttons()] == ["Original", "MIDI"]
    assert not any(button.isChecked() for button in listening._group.buttons())
    listening.set_dropdown(True)
    click(header(window, CONGAS).solo_button)
    assert listening.dropdown.text().strip("▾ ") != ""
