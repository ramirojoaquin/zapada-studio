"""The MIDI audio of the parts in the player: in MIDI and in Both it sounds in the mixer with the M, S, volume and
pan of each lane, with headless mpv (ao=null) and the mixer on a thread with the null output; in Original the
recording comes back."""
from types import SimpleNamespace

import pytest
from mix_work import make_mix_work, write_tone
from test_mix_player import FakeQueue, start_thread_host

from zapada.app.player.controller import PlayerController
from zapada.app.player.listening import ListeningMode
from zapada.app.player.mpv_video import create_mpv
from zapada.app.player.track_mixer import TrackMixer
from zapada.audio.mix_state import ORIGINAL_SOURCE, part_term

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
    controller.set_listening_mode(ListeningMode.TRANSCRIPTION)
    assert controller.is_part_midi_wanted() and controller.is_mix_sounding
    assert controller.listening_gains() == (1.0, 0.0)
    gains = controller._mixer_gains()
    assert gains[part_term("bass")] == 1.0 and gains["bass"] == 0.0 and gains["vocals"] == 0.0
    controller.resume()
    wait_for_sound(qtbot, controller, "bass", silent="vocals")
    controller.set_track_solo("vocals", True)
    assert controller._mixer_gains()[part_term("bass")] == 0.0
    controller.set_track_solo("vocals", False)
    controller.set_track_pan_percent("bass", -100)
    assert controller._mixer_pans()[part_term("bass")] == -1.0
    controller.set_listening_mode(ListeningMode.BOTH)
    controller.set_mix_balance(0.75)
    gains = controller._mixer_gains()
    assert gains[part_term("bass")] == 1.0 and gains["vocals"] == pytest.approx(0.5)
    assert not controller.start_optimize()
    controller.set_listening_mode(ListeningMode.ORIGINAL)
    assert not controller.is_part_midi_wanted() and controller.is_original_active() is False
    controller.set_track_pan_percent("bass", 0)
    assert controller.is_original_active() and controller.is_mix_sounding
    assert controller._mixer_gains()[ORIGINAL_SOURCE] == 1.0 and controller._mixer_gains()[part_term("bass")] == 0.0
    controller.attach_part_renders({})
    assert controller.part_render_tracks() == ()


def test_renders_attached_while_the_tracks_load_reach_the_mixer(midi_player, qtbot):
    controller = midi_player.controller
    controller.open_mix(midi_player.paths, WORK_ID)
    controller.attach_part_renders({**midi_player.renders, "tuba": midi_player.renders["bass"]})
    assert controller.part_render_tracks() == ("bass",)
    qtbot.waitUntil(lambda: controller._is_mix_loaded, timeout=10000)
    assert controller._sent_part_renders == midi_player.renders
    controller.set_listening_mode(ListeningMode.TRANSCRIPTION)
    controller.resume()
    wait_for_sound(qtbot, controller, "bass")
