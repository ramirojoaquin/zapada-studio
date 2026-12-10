"""Elección del renderizador de MIDI (piano abierto o soundfont del sistema), sus comandos y la normalización."""
from pathlib import Path

import mido
import numpy
import pytest
import soundfile

from zapada.audio import soundfont
from zapada.errors import CodedError


@pytest.fixture
def piano(tmp_path, monkeypatch):
    sfz = tmp_path / "piano.sfz"
    sfz.write_text("<region>")
    monkeypatch.setenv(soundfont.PIANO_SFZ_ENV, str(sfz))
    return sfz


def test_el_piano_abierto_se_toma_de_la_variable_de_entorno(piano):
    assert soundfont.find_piano_sfz() == piano


def test_sin_el_sfz_no_hay_piano_abierto(tmp_path, monkeypatch):
    monkeypatch.setenv(soundfont.PIANO_SFZ_ENV, str(tmp_path / "no-existe.sfz"))
    assert soundfont.find_piano_sfz() is None


def test_con_el_piano_abierto_se_renderiza_con_sfizz(piano, monkeypatch):
    monkeypatch.setattr(soundfont, "find_sfizz_render", lambda: "/bin/sfizz_render")
    command = soundfont.build_render_command(Path("/a.mid"), Path("/a.wav"))
    assert command[0] == "/bin/sfizz_render"
    assert command[command.index("--sfz") + 1] == str(piano)
    assert command[command.index("--wav") + 1] == "/a.wav"
    assert command[command.index("--samplerate") + 1] == str(soundfont.PIANO_SAMPLE_RATE)
    assert soundfont.missing_renderer_reason() is None


def test_sin_sfizz_cae_al_soundfont_del_sistema(piano, monkeypatch):
    monkeypatch.setattr(soundfont, "find_sfizz_render", lambda: None)
    monkeypatch.setattr(soundfont.shutil, "which", lambda name: "/bin/fluidsynth")
    monkeypatch.setattr(soundfont, "find_soundfont_file", lambda: Path("/sf.sf2"))
    command = soundfont.build_render_command(Path("/a.mid"), Path("/a.wav"))
    assert command[0] == "/bin/fluidsynth" and command[-2:] == ["/sf.sf2", "/a.mid"]


def test_sin_piano_cae_al_soundfont_del_sistema(tmp_path, monkeypatch):
    monkeypatch.setenv(soundfont.PIANO_SFZ_ENV, str(tmp_path / "no-existe.sfz"))
    monkeypatch.setattr(soundfont, "find_sfizz_render", lambda: "/bin/sfizz_render")
    monkeypatch.setattr(soundfont.shutil, "which", lambda name: "/bin/fluidsynth")
    monkeypatch.setattr(soundfont, "find_soundfont_file", lambda: Path("/sf.sf2"))
    assert soundfont.build_render_command(Path("/a.mid"), Path("/a.wav"))[0] == "/bin/fluidsynth"


@pytest.mark.parametrize(("has_fluidsynth", "has_soundfont", "code"), [
    (False, True, "fluidsynth-missing"), (True, False, "soundfont-missing")])
def test_sin_ningun_renderizador_se_explica_por_que(tmp_path, monkeypatch, has_fluidsynth, has_soundfont, code):
    monkeypatch.setenv(soundfont.PIANO_SFZ_ENV, str(tmp_path / "no-existe.sfz"))
    monkeypatch.setattr(soundfont, "find_sfizz_render", lambda: None)
    monkeypatch.setattr(soundfont.shutil, "which", lambda name: "/bin/fluidsynth" if has_fluidsynth else None)
    monkeypatch.setattr(soundfont, "find_soundfont_file", lambda: Path("/sf.sf2") if has_soundfont else None)
    assert soundfont.missing_renderer_reason() == code
    with pytest.raises(CodedError) as raised:
        soundfont.build_render_command(Path("/a.mid"), Path("/a.wav"))
    assert raised.value.info.code == code


def test_the_failure_code_depends_on_the_renderer():
    assert soundfont.failure_code(["/x/sfizz_render"]) == "sfizz-failed"
    assert soundfont.failure_code(["/x/sfizz_render.exe"]) == "sfizz-failed"
    assert soundfont.failure_code(["/x/fluidsynth"]) == "fluidsynth-failed"


def test_la_normalizacion_deja_el_pico_en_menos_1_dbfs(tmp_path):
    wav = tmp_path / "quiet.wav"
    tone = (0.05 * numpy.sin(numpy.linspace(0, 200, 48000))).astype("float32")
    soundfile.write(wav, numpy.stack([tone, tone], axis=1), 48000, subtype="PCM_24")
    soundfont.normalize_peak(wav)
    samples, _ = soundfile.read(wav)
    assert numpy.max(numpy.abs(samples)) == pytest.approx(soundfont.PEAK_TARGET, abs=1e-3)


def test_un_wav_en_silencio_no_se_toca(tmp_path):
    wav = tmp_path / "silence.wav"
    soundfile.write(wav, numpy.zeros((100, 2), dtype="float32"), 48000, subtype="PCM_16")
    soundfont.normalize_peak(wav)
    assert not numpy.any(soundfile.read(wav)[0])


@pytest.mark.skipif(soundfont.find_piano_sfz() is None or soundfont.find_sfizz_render() is None,
                    reason="el piano abierto no está instalado (zapada-studio install-piano-sound)")
def test_render_de_dos_notas_con_el_piano_abierto(tmp_path):
    midi = tmp_path / "two.mid"
    track = mido.MidiTrack([
        mido.Message("note_on", note=60, velocity=90, time=0), mido.Message("note_off", note=60, velocity=0, time=480),
        mido.Message("note_on", note=67, velocity=90, time=0), mido.Message("note_off", note=67, velocity=0, time=480)])
    mido.MidiFile(tracks=[track], ticks_per_beat=480).save(midi)
    output = tmp_path / "two.wav"
    soundfont.render_midi_to_wav(midi, output)
    samples, sample_rate = soundfile.read(output)
    assert sample_rate == soundfont.PIANO_SAMPLE_RATE
    assert numpy.max(numpy.abs(samples)) == pytest.approx(soundfont.PEAK_TARGET, abs=1e-3)
    assert len(samples) / sample_rate > 1.0


def test_generaluser_gs_va_antes_que_los_soundfonts_del_sistema(tmp_path, monkeypatch):
    monkeypatch.setattr(soundfont, "SOUNDFONT_CANDIDATES", (tmp_path / "sistema.sf2",))
    (tmp_path / "sistema.sf2").write_bytes(b"sf2")
    assert soundfont.find_soundfont_file({"ZAPADA_SOUNDS_DIR": str(tmp_path)}) == tmp_path / "sistema.sf2"
    generaluser = tmp_path / soundfont.GENERALUSER_SOUNDFONT
    generaluser.parent.mkdir(parents=True)
    generaluser.write_bytes(b"sf2")
    assert soundfont.find_soundfont_file({"ZAPADA_SOUNDS_DIR": str(tmp_path)}) == generaluser
