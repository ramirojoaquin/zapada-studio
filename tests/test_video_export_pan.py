"""The pan in the exported video: what is saved in work.json and what is requested by the CLI reach the audio plan."""
from mix_work import make_mix_work

from zapada.audio.mix_state import MixState, TrackSettings, save_mix_state
from zapada.works.audio_plan import AudioRequest, plan_audio, saved_mix

TONES = {"vocals": 220.0, "bass": 110.0, "drums": 330.0}


def test_the_saved_mix_carries_the_pans_of_the_work(tmp_path):
    paths = make_mix_work(tmp_path / "obra", seconds=2.0, tones=TONES)
    save_mix_state(paths, MixState(tracks={"bass": TrackSettings(pan_percent=-40)}))
    gains, pans, _eqs = saved_mix(paths, tuple(TONES))
    assert pans["bass"] == -0.4 and pans["vocals"] == 0.0
    assert gains["bass"] == 1.0


def test_a_work_with_only_a_pan_is_not_the_original_audio_and_the_plan_keeps_it(tmp_path):
    paths = make_mix_work(tmp_path / "obra", seconds=2.0, tones=TONES)
    save_mix_state(paths, MixState(tracks={"drums": TrackSettings(pan_percent=100)}))
    plan = plan_audio(AudioRequest(), paths)
    assert plan.pans["drums"] == 1.0 and plan.pans.get("bass", 0.0) == 0.0
    assert set(plan.source_paths) == set(TONES)


def test_the_pans_of_the_request_win_over_the_saved_ones(tmp_path):
    paths = make_mix_work(tmp_path / "obra", seconds=2.0, tones=TONES)
    save_mix_state(paths, MixState(tracks={"drums": TrackSettings(pan_percent=100)}))
    plan = plan_audio(AudioRequest(gains={name: 1.0 for name in TONES}, pans={"bass": -1.0}), paths)
    assert plan.pans["bass"] == -1.0 and plan.pans["drums"] == 0.0
