"""Lógica sin ventana de la app: reloj, índice de notas, práctica, trabajos, MIDI y atajos."""
import re
from pathlib import Path

import numpy as np

from zapada.app.player.midi_render import cached_wav_path, is_cache_current
from zapada.app.player.practice import LoopBounds, PracticeSession, has_loop_wrapped
from zapada.app.shortcuts import SHORTCUTS
from zapada.app.viewers.note_index import NoteIndex
from zapada.audio.playback_clock import PlaybackClock
from zapada.audio.soundfont import build_fluidsynth_command
from zapada.instruments.keyboard_geometry import is_black_key
from zapada.works.media import MediaKind
from zapada.works.pipeline import pipeline_steps
from zapada.works.work import WorkPaths

DOCS = Path(__file__).resolve().parents[1] / "docs" / "app.md"


def test_reloj_interpola_con_la_velocidad():
    clock = PlaybackClock(duration=100)
    clock.jump(10.0, monotonic=0.0)
    clock.set_speed(0.5, monotonic=0.0)
    clock.set_playing(True, monotonic=0.0)
    assert clock.now(monotonic=2.0) == 11.0
    clock.set_playing(False, monotonic=2.0)
    assert clock.now(monotonic=50.0) == 11.0


def test_reloj_salta_si_la_lectura_difiere_mucho_y_corrige_suave_si_no():
    clock = PlaybackClock(duration=100)
    clock.jump(0.0, monotonic=0.0)
    clock.set_playing(True, monotonic=0.0)
    clock.observe(30.0, monotonic=1.0)
    assert clock.now(monotonic=1.0) == 30.0
    clock.observe(31.02, monotonic=2.0)
    assert 30.99 < clock.now(monotonic=2.0) < 31.02


def test_reloj_no_pasa_de_la_duracion():
    clock = PlaybackClock(duration=5)
    clock.jump(4.0, monotonic=0.0)
    clock.set_playing(True, monotonic=0.0)
    assert clock.now(monotonic=10.0) == 5.0


def test_ventana_visible_del_piano_roll_solo_trae_lo_que_se_ve():
    notas = [{"pitch": 60 + i % 12, "start": i * 0.01, "end": i * 0.01 + 0.2, "velocity": 70} for i in range(10_000)]
    notas.append({"pitch": 40, "start": 0.0, "end": 100.0, "velocity": None})
    indice = NoteIndex(notas)
    visibles = indice.visible(50.0, 52.0)
    assert 150 < len(visibles) < 450
    assert np.all(visibles.ends > 50.0) and np.all(visibles.starts <= 52.0)
    assert 40 in set(visibles.pitches.tolist())
    assert len(indice.visible(500.0, 600.0)) == 0
    assert indice.sounding_pitches(50.005) >= {40}


def test_teclas_negras():
    assert [is_black_key(p) for p in (60, 61, 62, 63, 64)] == [False, True, False, True, False]


def test_practica_progresiva_sube_hasta_100():
    sesion = PracticeSession(start_percent=80, step_percent=10, repetitions=2)
    cambios = [sesion.complete_repetition() for _ in range(6)]
    assert cambios == [False, True, False, True, False, True]
    assert sesion.is_finished and sesion.speed_percent == 100
    assert sesion.complete_repetition() is False


def test_deteccion_de_vuelta_del_loop():
    limites = LoopBounds(10.0, 20.0)
    assert has_loop_wrapped(19.9, 10.1, limites)
    assert not has_loop_wrapped(15.0, 15.04, limites)
    assert not has_loop_wrapped(19.9, 19.95, limites)


def test_pasos_del_pipeline_completo():
    assert pipeline_steps() == ["transcribe-audio", "analyze", "score"]
    assert pipeline_steps(MediaKind.VIDEO) == ["transcribe-audio", "analyze", "score"]
    assert pipeline_steps(MediaKind.MIDI) == ["analyze", "score"]


def test_cache_del_wav_depende_de_la_fecha_del_midi(tmp_path):
    paths = WorkPaths(tmp_path)
    paths.midi_dir.mkdir(parents=True)
    paths.midi_file("audio").write_bytes(b"MThd")
    assert not is_cache_current(paths, "audio")
    cached_wav_path(paths, "audio").write_bytes(b"RIFF")
    assert is_cache_current(paths, "audio")
    paths.midi_file("audio").touch()
    import os
    os.utime(cached_wav_path(paths, "audio"), (1, 1))
    assert not is_cache_current(paths, "audio")


def test_comando_de_fluidsynth():
    comando = build_fluidsynth_command("fluidsynth", Path("/sf.sf2"), Path("/a.mid"), Path("/a.wav"))
    assert comando[0] == "fluidsynth" and "-F" in comando and comando[-2:] == ["/sf.sf2", "/a.mid"]


def test_cada_atajo_esta_en_la_guia():
    texto = DOCS.read_text(encoding="utf-8")
    faltan = [spec.label for spec in SHORTCUTS if spec.label not in texto]
    assert not faltan, f"faltan en docs/app.md: {faltan}"


def test_atajos_sin_duplicados():
    teclas = [key for spec in SHORTCUTS for key in spec.keys]
    assert len(teclas) == len(set(teclas))
    assert len({spec.action_id for spec in SHORTCUTS}) == len(SHORTCUTS)
    assert not re.search("[—–]", " ".join(spec.label for spec in SHORTCUTS))
