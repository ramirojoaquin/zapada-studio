"""The lyrics sung by the synthetic voice as a source of their track: in the mix of the player, Optimize and the
exports they sound with the M, S, volume and pan of their lane in place of its recording, and back to Original the
recording comes back."""
import json
from types import SimpleNamespace

import numpy
import pytest
import soundfile
from mix_work import RATE, make_mix_work
from test_mix_player import FakeQueue, start_thread_host

from zapada.app.player.controller import PlayerController
from zapada.app.player.listening import ListeningMode
from zapada.app.player.mpv_video import create_mpv
from zapada.app.player.track_mixer import TrackMixer
from zapada.audio.mix_proxy import add_part_sources
from zapada.audio.mix_state import (
    MIX_VERSION,
    ORIGINAL_SOURCE,
    MixState,
    TrackSettings,
    TrackSource,
    load_mix_state,
    part_term,
    playback_mix,
    sung_term,
)
from zapada.works.audio_plan import saved_mix

WORK_ID = "work-sung"
SECONDS = 6.0
STEMS = ("vocals", "bass")


def write_sung(path, frequency: float, seconds: float) -> None:
    """A sung track as the step writes it: 16-bit stereo FLAC at the tracks' rate."""
    path.parent.mkdir(parents=True, exist_ok=True)
    time = numpy.arange(int(seconds * RATE)) / RATE
    tone = (0.2 * numpy.sin(2 * numpy.pi * frequency * time)).astype(numpy.float32)
    soundfile.write(str(path), numpy.stack([tone, tone], axis=1), RATE, subtype="PCM_16")


def test_a_sung_track_plays_in_place_of_its_recording_with_the_lane_controls():
    state = MixState(tracks={"vocals": TrackSettings(volume_percent=50, pan_percent=-40,
                                                     source=TrackSource.SUNG)})
    gains, pans, _ = playback_mix(state, STEMS, (), sung=("vocals",))
    assert gains["vocals"] == 0.0 and gains["bass"] == 1.0
    assert 0.0 < gains[sung_term("vocals")] < 1.0 and pans[sung_term("vocals")] == pytest.approx(-0.4)
    muted = MixState(tracks={"vocals": TrackSettings(is_muted=True, source=TrackSource.SUNG)})
    assert playback_mix(muted, STEMS, (), sung=("vocals",))[0][sung_term("vocals")] == 0.0


def test_without_its_sung_track_or_with_another_source_the_recording_plays():
    state = MixState(tracks={"vocals": TrackSettings(source=TrackSource.SUNG)})
    assert sung_term("vocals") not in playback_mix(state, STEMS, ())[0]
    original = playback_mix(MixState(), STEMS, (), sung=("vocals",))[0]
    assert original["vocals"] == 1.0 and sung_term("vocals") not in original
    midi = MixState(tracks={"vocals": TrackSettings(source=TrackSource.MIDI)})
    gains = playback_mix(midi, STEMS, ("vocals",), sung=("vocals",))[0]
    assert part_term("vocals") in gains and sung_term("vocals") not in gains


def test_the_exports_mix_the_saved_sung_source_from_its_file(tmp_path):
    paths = make_mix_work(tmp_path / "work", seconds=1.0, tones={"vocals": 330.0, "bass": 110.0})
    sung = paths.sung_track_file("vocals")
    write_sung(sung, 440.0, 1.0)
    document = {**load_work(paths), "mix": {"version": MIX_VERSION, "tracks": {"vocals": {"source": "sung"}}}}
    paths.work_file.write_text(json.dumps(document), encoding="utf-8")
    gains, _, _ = saved_mix(paths, STEMS)
    assert gains[sung_term("vocals")] == 1.0 and gains["vocals"] == 0.0
    assert add_part_sources({}, paths, gains) == {sung_term("vocals"): str(sung)}
    sung.unlink()
    assert saved_mix(paths, STEMS) is None


def load_work(paths) -> dict:
    return json.loads(paths.work_file.read_text(encoding="utf-8"))


@pytest.fixture
def sung_player(tmp_path, monkeypatch, qtbot):
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    paths = make_mix_work(tmp_path / "work", seconds=SECONDS, work_id=WORK_ID, with_video=True)
    controller = PlayerController(create_mpv(headless=True), track_mixer=TrackMixer(host_starter=start_thread_host))
    queue = FakeQueue()
    controller.attach_job_queue(queue)
    controller.load(paths.root / "Video" / "proxy.mkv")
    qtbot.waitUntil(lambda: controller.clock.duration > SECONDS - 1, timeout=10000)
    controller.open_mix(paths, WORK_ID)
    qtbot.waitUntil(lambda: controller._is_mix_loaded, timeout=10000)
    yield SimpleNamespace(controller=controller, paths=paths, queue=queue)
    controller.shutdown()


def test_the_player_mixes_the_sung_lyrics_once_the_step_wrote_them(sung_player, qtbot):
    controller, paths = sung_player.controller, sung_player.paths
    track = controller.mix_track_ids()[0]
    sung = paths.sung_track_file(track)
    write_sung(sung, 660.0, SECONDS)
    assert not controller.has_sung_track(track)
    controller.refresh_sung_tracks()
    assert controller.has_sung_track(track) and controller._sent_sources[sung_term(track)] == str(sung)
    assert controller._mixer_gains()[sung_term(track)] == 0.0
    controller.set_track_source(track, "sung")
    assert controller.listening_mode == ListeningMode.ORIGINAL
    gains = controller._mixer_gains()
    assert gains[sung_term(track)] == 1.0 and gains[track] == 0.0 and gains[ORIGINAL_SOURCE] == 0.0
    controller._save_mix_state()
    assert load_mix_state(paths).settings(track).source == TrackSource.SUNG
    assert controller.start_optimize()
    assert f"{sung_term(track)}=1.0" in sung_player.queue.jobs[-1].arguments
    controller.set_transpose(2)
    assert controller._mixer_audio()[1] == 2
    controller.set_track_source(track, "original")
    assert controller._mixer_gains()[sung_term(track)] == 0.0 and controller.is_original_active()
