"""The MIDI audio of the parts in the player: a track with the MIDI source sounds in the mixer with the M, S, volume
and pan of its lane, with headless mpv (ao=null) and the mixer on a thread with the null output, and the tracks
that keep the Original source are untouched; back to Original the recording comes back."""
from types import SimpleNamespace

import pytest
from mix_work import make_mix_work, write_tone
from test_mix_player import FakeQueue, start_thread_host

from zapada.app.player.controller import PlayerController
from zapada.app.player.listening import ListeningMode
from zapada.app.player.mpv_video import create_mpv
from zapada.app.player.track_mixer import TrackMixer
from zapada.audio.mix_state import ORIGINAL_SOURCE, TrackSource, load_mix_state, part_term

WORK_ID = "work-midi"
SECONDS = 6.0


@pytest.fixture
def midi_player(tmp_path, monkeypatch, qtbot):
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    paths = make_mix_work(tmp_path / "work", seconds=SECONDS, work_id=WORK_ID, with_video=True)
    renders = {"bass": paths.midi_dir / "renders" / "bass.midi.wav"}
    renders["bass"].parent.mkdir(parents=True)
    write_tone(renders["bass"], 440.0, SECONDS)
    controller = PlayerController(create_mpv(headless=True), track_mixer=TrackMixer(host_starter=start_thread_host))
    queue = FakeQueue()
    controller.attach_job_queue(queue)
    controller.load(paths.root / "Video" / "proxy.mkv")
    qtbot.waitUntil(lambda: controller.clock.duration > SECONDS - 1, timeout=10000)
    controller.open_mix(paths, WORK_ID)
    qtbot.waitUntil(lambda: controller._is_mix_loaded, timeout=10000)
    yield SimpleNamespace(controller=controller, paths=paths, renders=renders, queue=queue)
    controller.shutdown()


def wait_for_sound(qtbot, controller: PlayerController, track: str, silent: str = "") -> None:
    """The meters until lane `track` sounds and `silent` is quiet (the first blocks arrive with the ramp
    from the previous gains)."""
    heard: list[dict] = []
    controller.track_levels_changed.connect(heard.append)
    qtbot.waitUntil(lambda: any(levels[track] > 0.05 and levels.get(silent, 0.0) == 0.0 for levels in heard),
                    timeout=5000)
    controller.track_levels_changed.disconnect(heard.append)


def test_midi_mode_plays_each_part_render_with_the_lane_controls(midi_player, qtbot):
    controller = midi_player.controller
    controller.attach_part_renders(midi_player.renders)
    assert controller.part_render_tracks() == ("bass",) and controller.is_mix_sounding
    assert controller._mixer_gains()[part_term("bass")] == 0.0
    controller.set_track_source("bass", "midi")
    assert controller.is_part_midi_wanted() and controller.is_mix_sounding
    assert controller.listening_mode == ListeningMode.TRANSCRIPTION
    assert controller.listening_gains() == (1.0, 0.0)
    gains = controller._mixer_gains()
    assert gains[part_term("bass")] == 1.0 and gains["bass"] == 0.0 and gains["vocals"] == 1.0
    controller.resume()
    wait_for_sound(qtbot, controller, "bass")
    controller.set_track_solo("vocals", True)
    assert controller._mixer_gains()[part_term("bass")] == 0.0
    controller.set_track_solo("vocals", False)
    controller.set_track_pan_percent("bass", -100)
    assert controller._mixer_pans()[part_term("bass")] == -1.0
    controller.set_track_pan_percent("bass", 0)
    assert controller.start_optimize()
    arguments = midi_player.queue.jobs[-1].arguments
    assert f"{part_term('bass')}=1.0" in arguments and "bass=0.0" in arguments and "vocals=1.0" in arguments
    assert controller.current_playback_mix()[0][part_term("bass")] == 1.0
    assert not controller.is_original_playback()
    controller.set_track_pan_percent("bass", -100)
    controller.set_track_source("bass", "original")
    assert not controller.is_part_midi_wanted() and controller.is_original_active() is False
    controller.set_track_pan_percent("bass", 0)
    assert controller.is_original_active() and controller.is_mix_sounding
    assert controller._mixer_gains()[ORIGINAL_SOURCE] == 1.0 and controller._mixer_gains()[part_term("bass")] == 0.0
    controller.attach_part_renders({})
    assert controller.part_render_tracks() == ()


def test_optimize_of_a_midi_track_renders_the_gains_the_mixer_plays_and_changes_the_key(midi_player):
    controller = midi_player.controller
    controller.attach_part_renders(midi_player.renders)
    controller.set_track_source("bass", "midi")
    key = controller.current_proxy_key()
    assert controller.start_optimize()
    arguments = midi_player.queue.jobs[-1].arguments
    gains = controller._mixer_gains()
    for name in ("bass", "vocals", part_term("bass")):
        assert f"{name}={gains[name]!r}" in arguments
    controller.set_track_source("bass", "original")
    assert controller.current_proxy_key() != key


def test_the_chosen_sound_of_a_midi_track_changes_the_optimize_key(midi_player):
    controller = midi_player.controller
    controller.attach_part_renders(midi_player.renders)
    controller.set_track_source("bass", "midi")
    key = controller.current_proxy_key()
    controller.set_track_sound("bass", "harp")
    assert controller.current_proxy_key() != key
    controller.set_track_sound("bass", "")
    assert controller.current_proxy_key() == key
    controller.set_fine_tuning(20, 440)
    assert controller.current_proxy_key() != key


def test_switching_one_track_to_midi_changes_only_its_source_in_the_mix(midi_player):
    controller = midi_player.controller
    controller.attach_part_renders(midi_player.renders)
    before = controller._mixer_gains()
    assert before[ORIGINAL_SOURCE] == 1.0 and before[part_term("bass")] == 0.0
    controller.set_track_source("bass", "midi")
    after = controller._mixer_gains()
    others = [track for track in controller.mix_track_ids() if track != "bass"]
    assert after["bass"] == 0.0 and after[part_term("bass")] == 1.0
    assert after[ORIGINAL_SOURCE] == 0.0 and all(after[track] == 1.0 for track in others)
    controller.set_track_source("bass", "original")
    assert controller._mixer_gains() == before


def test_the_source_of_each_track_is_saved_with_the_work(midi_player):
    controller = midi_player.controller
    controller.attach_part_renders(midi_player.renders)
    controller.set_all_track_sources(TrackSource.MIDI)
    assert controller.midi_track_count() == (len(controller.mix_track_ids()), len(controller.mix_track_ids()))
    controller.set_track_source("vocals", "original")
    assert controller.midi_source_tracks() == tuple(t for t in controller.mix_track_ids() if t != "vocals")
    controller._save_mix_state()
    assert load_mix_state(midi_player.paths).settings("bass").source == TrackSource.MIDI
    assert load_mix_state(midi_player.paths).settings("vocals").source == TrackSource.ORIGINAL


def test_renders_attached_while_the_tracks_load_reach_the_mixer(midi_player, qtbot):
    controller = midi_player.controller
    controller.open_mix(midi_player.paths, WORK_ID)
    controller.attach_part_renders({**midi_player.renders, "tuba": midi_player.renders["bass"]})
    assert controller.part_render_tracks() == ("bass",)
    qtbot.waitUntil(lambda: controller._is_mix_loaded, timeout=10000)
    assert controller._sent_part_renders == midi_player.renders
    controller.set_track_source("bass", "midi")
    controller.resume()
    wait_for_sound(qtbot, controller, "bass")
