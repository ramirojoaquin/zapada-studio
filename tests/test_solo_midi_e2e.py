"""S on every kind of track, while the tracks play their recording and while they play their MIDI, with real clicks on
the Tracks panel rows and the listening selector: a percussion instrument inside the drums recording, a DrumSep track
of split percussion, a drum kit piece, a pitched instrument, a group (Vocals), a child of a curated family and a vocal
track. What sounds is read from the mixer (each file with a gain) and from the live voices (which voice is heard, with
which sound): a percussion voice is the drum kit, never a pitched program. Taking the S off gives back exactly the sound
from before: the original recording with no voice heard, or the whole MIDI again. The voices run in a thread with stub
synthesizers, as in test_live_voices_e2e."""
from __future__ import annotations

from pathlib import Path

import pytest
from curated_work import write_curation, write_stem_curation
from mix_work import make_mix_work
from PySide6.QtCore import QSettings
from test_live_voices import StubSynth
from test_live_voices_e2e import FakeVoicesHost
from test_mix_integration_e2e import click, open_tracks_panel
from test_part_midi_e2e import choose_listening

from zapada.app import main_window
from zapada.app.i18n import install_language
from zapada.app.player.listening import ListeningMode
from zapada.app.player.live_voices import LiveVoices
from zapada.app.settings import AppSettings
from zapada.app.work import work_listening, work_loader
from zapada.audio.instrument_sounds import NAKED_DRUMS, ResolvedSound, instrument_sound
from zapada.audio.live_voices import plan_midi_playback
from zapada.audio.mix_state import TrackSource
from zapada.audio.track_tree import find_node, read_work_tracks
from zapada.instruments.percussion_sounds import lane_of_note
from zapada.runtime.resource_budget import RAM_MARGIN_MB
from zapada.separation.percussion_tracks import write_percussion_tracks
from zapada.separation.stems import StemsManifest, read_manifest_or_none, write_manifest
from zapada.transcription.notes_io import write_notes_file
from zapada.transcription.track_notes import record_track, track_notes_file, track_source

SECONDS = 6.0
TIMEOUT_MS = 15000
BAND = ("vocals", "lead_vocals", "backing_vocals", "drums", "bass", "guitar", "other")
KIT_PIECES = {"kick": 36, "snare": 38, "toms": 45, "hi_hat": 42, "ride": 51, "crash": 49}
SPLIT = {"toms": ("hand-drums",), "snare": ("cowbell-agogo",), "hi_hat": ("shakers",)}
SHARED_LANES = ("hand-drums", "cowbell-agogo", "shakers")
MELODIES = {"bass": 40, "guitar": 55, "lead_vocals": 64, "backing_vocals": 57, "other/clarinet": 62,
            "other/saxophone": 50}
INSTRUMENTS = {"bass": "bass-4-string", "guitar": "guitar", "lead_vocals": "tenor", "backing_vocals": "choir",
               "other/clarinet": "clarinet-bb", "other/saxophone": "alto-sax"}

pytestmark = pytest.mark.usefixtures("english")


@pytest.fixture(scope="module", autouse=True)
def process_pool():
    yield
    work_loader.shutdown_process_pool()


@pytest.fixture
def english():
    install_language("en")
    yield
    install_language("en")


def lane_pitch(lane: str) -> int:
    return next(pitch for pitch in range(128) if (found := lane_of_note(pitch)) is not None and found.id == lane)


def hits(pitches: list[int]) -> list[dict]:
    return [{"pitch": pitch, "start": 0.2 + 0.4 * index + 0.05 * row, "end": 0.3 + 0.4 * index + 0.05 * row,
             "velocity": 90} for row, pitch in enumerate(pitches) for index in range(10)]


def write_track(paths, track: str, notes: list[dict], entry: dict) -> None:
    write_notes_file(track_notes_file(paths, track), track_source(track), notes, [])
    record_track(paths, track, entry)


def make_band_work(root: Path, drums: str) -> Path:
    """A band with vocals (lead and backing), a bass, a guitar, Woodwinds (clarinet and saxophone) in the background
    and drums heard as `drums`: percussion inside one recording, percussion split by DrumSep, or a drum kit."""
    stems = BAND + (tuple(SPLIT) if drums == "split" else tuple(KIT_PIECES) if drums == "kit" else ())
    paths = make_mix_work(root, seconds=SECONDS, tones={name: 110.0 + 30.0 * index for index, name in enumerate(stems)},
                          work_id=f"solo-{drums}", with_video=True)
    write_curation(paths, SECONDS, with_question=False, explained=0.61)
    write_stem_curation(paths, {"vocals": -7.0, "drums": -6.0, "bass": -8.0, "guitar": -8.0, "other": -9.0},
                        drums_kind="drum-kit" if drums == "kit" else "percussion")
    for track, root_pitch in MELODIES.items():
        notes = [{"pitch": root_pitch + index % 5, "start": 0.5 * index, "end": 0.5 * index + 0.4, "velocity": 80}
                 for index in range(10)]
        write_track(paths, track, notes, {"instrument": INSTRUMENTS[track]})
    if drums == "kit":
        write_track(paths, "drums", hits(list(KIT_PIECES.values())), {"instrument": "drum-kit"})
        return paths.root
    lanes = SHARED_LANES if drums == "percussion" else tuple(lane for held in SPLIT.values() for lane in held)
    write_track(paths, "drums", hits([lane_pitch(lane) for lane in lanes]),
                {"instrument": "percussion", "lanes": dict.fromkeys(lanes, 10)})
    if drums == "split":
        manifest = read_manifest_or_none(paths.stems_manifest_file)
        write_manifest(paths.stems_manifest_file, StemsManifest(manifest.sample_rate, manifest.stems,
                                                                split_sources=["drums"]))
        write_percussion_tracks(paths.percussion_tracks_file, SPLIT)
    return paths.root


def ram_for_voices(count: int) -> int:
    """The free memory (MB) that lets `count` voices load ahead of their use."""
    return RAM_MARGIN_MB + count * work_listening.PRELOAD_VOICE_RAM_MB


def fake_sound(part) -> ResolvedSound:
    """The sound the part would have, with a stand-in SFZ path so every part can sound live."""
    sound = instrument_sound(part.sound_id or part.instrument, part.family)
    return ResolvedSound(sound, Path(sound.sampled or f"general-midi-{sound.gm_program}.sfz"))


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    monkeypatch.setattr(work_listening, "resolve_part_sound", fake_sound)
    # Every voice of the work loads ahead, whatever memory the machine has free (a 7 GB runner had room for 3).
    monkeypatch.setattr(work_listening, "read_available_ram_mb", lambda: ram_for_voices(len(MELODIES) + 10))
    monkeypatch.setattr(work_listening, "plan_midi_playback",
                        lambda tracks, is_live_available, current_live, wanted: plan_midi_playback(
                            tracks, is_live_available, current_live, limit_percent=1000.0, wanted=wanted))
    from zapada.app.work import work_view
    monkeypatch.setattr(work_view, "LiveVoices", lambda clock, parent: LiveVoices(
        clock, parent, FakeVoicesHost(lambda _spec, _scratch: StubSynth()), lambda: True))
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    window.work_view.live_voices.enable()
    yield window
    window.work_view.mix.popover.hide()
    window.work_view.shutdown()


def open_work(qtbot, window, root: Path) -> None:
    window.open_work(root)
    controller = window.work_view.controller
    qtbot.waitUntil(lambda: not window.work_view.sources_task.is_running, timeout=TIMEOUT_MS)
    qtbot.waitUntil(lambda: controller._is_mix_loaded, timeout=TIMEOUT_MS)
    open_tracks_panel(window)
    # Every voice of the work loads ahead, while the tracks play their recording.
    qtbot.waitUntil(lambda: bool(controller.live_tracks()) and all(
        controller.live_voices.is_voice_ready(track) for track in controller.live_tracks()), timeout=TIMEOUT_MS)


def solo_button(window, track: str):
    """The S of the track: on its row of the Tracks panel (the groups above it unfolded), or on its lane header when the
    multitrack holds the controls of a track with a lane of its own."""
    rows = window.work_view.mix.panel.rows
    node = find_node(read_work_tracks(window.work_view.paths.root).tree, track)
    for ancestor in node.ancestors:
        if ancestor in rows and not rows[ancestor].is_expanded():
            click(rows[ancestor].expand_button)
    button = rows[track].solo_button
    if not button.isVisible():
        button = window.work_view.multitrack.view.headers[track].solo_button
    assert button.isVisible() and button.isEnabled()
    return button


def heard_voices(window) -> set[str]:
    voices = window.work_view.controller.live_voices
    return {track for track, (gain, _pan) in voices._levels.items() if gain > 0.0}


def heard_files(window) -> set[str]:
    return {name for name, gain in window.work_view.controller._mixer_gains().items() if gain > 1e-9}


def voice_sound(window, track: str):
    return window.work_view.controller.live_voices._tracks[track].sound.sound


def assert_original_back(window) -> None:
    controller = window.work_view.controller
    assert controller.mix_state().tracks == {} and controller.is_original_active()
    assert heard_voices(window) == set() and heard_files(window) == {"original"}
    assert not controller.is_transcription_wanted() and controller.listening_gains() == (1.0, 0.0)


# (work, track, voices heard while the track is soloed in MIDI: its own, or its children's for a group)
KINDS = [("percussion", "drums/hand-drums", {"drums/hand-drums"}),
         ("split", "toms", {"toms"}),
         ("kit", "snare", {"snare"}),
         ("percussion", "bass", {"bass"}),
         ("percussion", "vocals", {"lead_vocals", "backing_vocals"}),
         ("percussion", "other/clarinet", {"other/clarinet"}),
         ("percussion", "lead_vocals", {"lead_vocals"})]
PERCUSSION_TRACKS = {"drums", "drums/hand-drums", "drums/cowbell-agogo", "drums/shakers", "toms", "snare", "hi_hat",
                     *KIT_PIECES}


def test_only_the_voices_the_free_memory_allows_load_ahead(qtbot, window, tmp_path, monkeypatch):
    """While the tracks play their recording the voices load ahead only while the free memory keeps its margin: with
    room for 2, 2 load and the others wait until their track plays its MIDI."""
    monkeypatch.setattr(work_listening, "read_available_ram_mb", lambda: ram_for_voices(2))
    open_work(qtbot, window, make_band_work(tmp_path / "band", "percussion"))
    assert len(window.work_view.controller.live_tracks()) == 2


@pytest.mark.parametrize("drums,track,soloed_voices", KINDS, ids=[track for _, track, _ in KINDS])
def test_solo_while_the_recording_plays_sounds_the_track_and_its_end_gives_the_original_back(
        qtbot, window, tmp_path, drums, track, soloed_voices):
    open_work(qtbot, window, make_band_work(tmp_path / "band", drums))
    controller = window.work_view.controller
    click(solo_button(window, track))
    state = controller.mix_state()
    assert state.settings(track).is_soloed
    if track.startswith("drums/"):
        # Its sound is inside the drums recording: it plays as MIDI, with the drum kit, alone.
        assert state.settings(track).source == TrackSource.MIDI and state.settings("drums") == type(
            state.settings("drums"))()
        qtbot.waitUntil(lambda: heard_voices(window) == {track}, timeout=TIMEOUT_MS)
        assert voice_sound(window, track).is_percussion and voice_sound(window, track).sampled == NAKED_DRUMS
        assert heard_files(window) == set()
    else:
        assert state.settings(track).source == TrackSource.ORIGINAL
        assert heard_voices(window) == set() and "original" not in heard_files(window)
    assert not controller.is_transcription_wanted() and controller.listening_gains() == (1.0, 0.0)

    click(solo_button(window, track))
    qtbot.waitUntil(lambda: heard_voices(window) == set(), timeout=TIMEOUT_MS)
    assert_original_back(window)


@pytest.mark.parametrize("drums,track,soloed_voices", KINDS, ids=[track for _, track, _ in KINDS])
def test_solo_while_the_midi_plays_sounds_only_the_track_with_its_sound_and_its_end_gives_the_whole_midi_back(
        qtbot, window, tmp_path, drums, track, soloed_voices):
    open_work(qtbot, window, make_band_work(tmp_path / "band", drums))
    controller = window.work_view.controller
    transport = window.work_view.transport
    button = solo_button(window, track)
    choose_listening(qtbot, transport, ListeningMode.TRANSCRIPTION)
    whole = {"drums", *(part for part in MELODIES)}
    # The voices were loaded ahead: the switch is heard at once, the drums as one whole kit.
    assert heard_voices(window) == whole and heard_files(window) <= {"other"}
    before = controller.mix_state()

    click(button)
    qtbot.waitUntil(lambda: heard_voices(window) == soloed_voices, timeout=TIMEOUT_MS)
    assert heard_files(window) == set()
    for voice in soloed_voices & PERCUSSION_TRACKS:
        assert voice_sound(window, voice).is_percussion and voice_sound(window, voice).sampled == NAKED_DRUMS
    assert controller.midi_loading_tracks() == frozenset()

    click(button)
    qtbot.waitUntil(lambda: heard_voices(window) == whole, timeout=TIMEOUT_MS)
    assert controller.mix_state().tracks == before.tracks
    assert voice_sound(window, "drums").is_percussion and voice_sound(window, "drums").sampled == NAKED_DRUMS

    choose_listening(qtbot, transport, ListeningMode.ORIGINAL)
    qtbot.waitUntil(lambda: heard_voices(window) == set(), timeout=TIMEOUT_MS)
    assert_original_back(window)
