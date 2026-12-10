"""Micrófono en la práctica (COMP-05) de punta a punta con clics reales (QtTest) y la entrada falsa de
`fake_audio_input.py`: se prende Mi voz y se canta afinado y desafinado, y el modo espera con micrófono avanza con la
nota esperada y se queda esperando con una equivocada. Ningún micrófono ni reproductor reales."""
from __future__ import annotations

import numpy as np
import pytest
from fake_audio_input import FakeInputBackend
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from test_fingering_viewers_e2e import right_click
from test_wait_session import KEYBOARD_PORT, NOTES, FakeBackend, FakeController

from zapada.app.player.input_services import MicrophoneService, MidiService
from zapada.app.settings import AppSettings
from zapada.app.tasks.jobs import JobQueue
from zapada.app.viewers.note_index import HAND_RIGHT, HandNoteIndex
from zapada.app.viewers.viewer_catalog import find_instrument
from zapada.app.viewers.voice.voice_viewer import build_voice_notes
from zapada.app.work.wait_mode import HandChoice
from zapada.app.work.wait_panel import WaitPanel
from zapada.app.work.wait_session import INPUT_MIDI, INPUT_VOICE, WaitSession
from zapada.app.work.work_view import WorkView
from zapada.audio import tuning
from zapada.audio.audio_input import AudioInput
from zapada.audio.midi_io import AUTO_PORT
from zapada.audio.playback_clock import PlaybackClock

SAMPLE_RATE = 48_000


def sine(midi: float, seconds: float = 0.7) -> np.ndarray:
    elapsed = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return (0.25 * np.sin(2 * np.pi * tuning.midi_to_frequency(midi) * elapsed)).astype(np.float32)


def silence(seconds: float = 0.4) -> np.ndarray:
    return np.zeros(int(seconds * SAMPLE_RATE), dtype=np.float32)


@pytest.fixture
def backend():
    return FakeInputBackend(SAMPLE_RATE)


def left_click(widget) -> None:
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)


def make_work_view(qtbot, tmp_path, backend) -> WorkView:
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    view = WorkView(JobQueue(), settings, audio_input=AudioInput(backend))
    qtbot.addWidget(view)
    view.resize(1280, 800)
    view.show()
    return view


def test_mi_voz_con_clics_dibuja_lo_cantado_afinado_y_desafinado_y_suelta_el_micrófono(qtbot, tmp_path, backend):
    view = make_work_view(qtbot, tmp_path, backend)
    voice = view.stage.voice
    voice.set_voice(build_voice_notes(np.array([-50.0]), np.array([100.0]), np.array([64]), find_instrument("tenor")), None)
    # Sin mpv el reloj de la obra se detiene solo: Mi voz y el micrófono miran un reloj propio que suena.
    playing_clock = PlaybackClock()
    playing_clock.jump(10.0)
    playing_clock.set_playing(True)
    view.song_viewers.clock = view.microphone.clock = playing_clock
    button = view.stage.voice_options.my_voice_button
    assert backend.running_streams == 0
    left_click(button)
    assert button.isChecked() and voice.is_my_voice_visible and backend.running_streams == 1
    stream = backend.active_stream
    stream.push(sine(64.1))
    qtbot.waitUntil(lambda: len(voice.my_voice_points()[0]) >= 4, timeout=5000)
    times, midis = voice.my_voice_points()
    _shown, cents = voice.my_voice_placement(times, midis)
    voiced = cents[~np.isnan(cents)]
    assert len(voiced) >= 3 and np.all(np.abs(voiced) <= 50)
    qtbot.wait(500)  # termina de llegar lo que quedaba del análisis anterior
    voice.clear_my_voice()
    stream.push(sine(64.8, 1.5))
    qtbot.waitUntil(lambda: len(voice.my_voice_points()[0]) >= 12, timeout=5000)
    times, midis = voice.my_voice_points()
    _shown, cents = voice.my_voice_placement(times, midis)
    voiced = cents[~np.isnan(cents)]
    # Las primeras lecturas de una toma mezclan el final de la anterior: cuentan las últimas.
    assert len(voiced) >= 5 and np.all(np.abs(voiced[-3:]) > 50)
    right_click(button)
    assert not button.isChecked() and not voice.is_my_voice_visible
    assert backend.running_streams == 0


def test_mi_voz_con_el_reloj_detenido_no_dibuja(qtbot, tmp_path, backend):
    view = make_work_view(qtbot, tmp_path, backend)
    view.song_viewers.clock = PlaybackClock()
    left_click(view.stage.voice_options.my_voice_button)
    backend.active_stream.push(sine(64.0))
    qtbot.wait(300)
    assert len(view.stage.voice.my_voice_points()[0]) == 0
    view.stage.voice_options.my_voice_button.setChecked(False)
    assert backend.running_streams == 0


class MicrophoneScene:
    """El modo de espera con el micrófono falso: el panel real, el servicio real y un reproductor falso."""

    def __init__(self, backend: FakeInputBackend, qtbot) -> None:
        self.controller = FakeController()
        self.midi = MidiService(lambda: FakeBackend([KEYBOARD_PORT], []))
        self.midi.configure(AUTO_PORT, "")
        self.clock = PlaybackClock()
        self.clock.set_playing(True)
        self.microphone = MicrophoneService(AudioInput(backend), self.clock, lambda: 0.0)
        self.session = WaitSession(self.controller, self.midi, microphone=self.microphone)
        self.session.set_notes(HandNoteIndex(NOTES))
        self.session.set_hand_choice(HandChoice.RIGHT)
        self.panel = WaitPanel(self.session)
        qtbot.addWidget(self.panel)
        self.panel.show()
        self.backend = backend

    def sing(self, midi: float, qtbot) -> None:
        """Entrega la toma de a unos bloques y espera a que el análisis vacíe la cola antes de seguir: así no se
        descartan bloques por la carga de la máquina y el resultado no depende de la velocidad del hilo de análisis."""
        stream = self.backend.active_stream
        samples = np.concatenate([silence(), sine(midi), silence()])
        step = stream._block_frames * 8
        for start in range(0, len(samples), step):
            stream.push(samples[start:start + step])
            while self.microphone._blocks.qsize() > 0:
                qtbot.wait(2)


@pytest.fixture
def mic_scene(qtbot, backend):
    scene = MicrophoneScene(backend, qtbot)
    yield scene
    scene.session.set_enabled(False)


def choose_microphone(scene: MicrophoneScene) -> None:
    combo = scene.panel.source_combo
    combo.setCurrentIndex(combo.findData(INPUT_VOICE))
    assert scene.session.input_source == INPUT_VOICE


def test_la_espera_con_micrófono_avanza_con_la_nota_afinada_y_se_queda_con_la_equivocada(qtbot, mic_scene):
    choose_microphone(mic_scene)
    left_click(mic_scene.panel.toggle_button)
    assert mic_scene.session.is_enabled and mic_scene.backend.running_streams == 1
    mic_scene.controller.play_to(1.0)
    assert mic_scene.session.is_waiting and mic_scene.session.tracker.expected_pitches() == {60: HAND_RIGHT}
    mic_scene.controller.log.clear()
    mic_scene.sing(62.0, qtbot)
    qtbot.waitUntil(lambda: mic_scene.session.stats().hand(HAND_RIGHT).wrong == 1, timeout=5000)
    assert mic_scene.session.is_waiting and "resume" not in mic_scene.controller.log
    mic_scene.sing(60.2, qtbot)
    qtbot.waitUntil(lambda: "resume" in mic_scene.controller.log, timeout=5000)
    assert not mic_scene.session.is_waiting
    stats = mic_scene.session.stats().hand(HAND_RIGHT)
    assert (stats.hits, stats.wrong) == (1, 1)


def test_la_espera_con_micrófono_acepta_otra_octava_y_rechaza_setenta_cents(qtbot, mic_scene):
    choose_microphone(mic_scene)
    mic_scene.session.set_enabled(True)
    mic_scene.controller.play_to(1.0)
    mic_scene.sing(60.7 - 12, qtbot)
    qtbot.waitUntil(lambda: mic_scene.session.stats().hand(HAND_RIGHT).wrong == 1, timeout=5000)
    assert mic_scene.session.is_waiting
    mic_scene.sing(60.0 - 12 + 0.3, qtbot)
    qtbot.waitUntil(lambda: not mic_scene.session.is_waiting, timeout=5000)
    assert mic_scene.session.stats().hand(HAND_RIGHT).hits == 1


def test_con_el_teclado_midi_la_espera_sigue_igual_y_el_micrófono_no_se_abre(qtbot, mic_scene):
    assert mic_scene.session.input_source == INPUT_MIDI
    mic_scene.session.set_enabled(True)
    assert mic_scene.backend.running_streams == 0
    mic_scene.session.set_enabled(False)


def test_el_micrófono_se_comparte_entre_mi_voz_y_la_espera_y_se_suelta_al_final(qtbot, mic_scene):
    choose_microphone(mic_scene)
    mic_scene.session.set_enabled(True)
    assert mic_scene.microphone.acquire("voice")
    assert mic_scene.backend.running_streams == 1
    mic_scene.session.set_enabled(False)
    assert mic_scene.backend.running_streams == 1
    mic_scene.microphone.release("voice")
    assert mic_scene.backend.running_streams == 0


def test_clic_derecho_en_el_origen_vuelve_al_teclado_midi(qtbot, mic_scene):
    choose_microphone(mic_scene)
    right_click(mic_scene.panel.source_combo)
    assert mic_scene.session.input_source == INPUT_MIDI


def test_el_piano_acustico_detecta_por_bloques_la_nota_esperada(qtbot, mic_scene):
    combo = mic_scene.panel.source_combo
    combo.setCurrentIndex(2)
    mic_scene.session.set_enabled(True)
    mic_scene.controller.play_to(1.0)
    chord = sine(60.0, 1.0) + 0.5 * sine(72.0, 1.0)
    mic_scene.backend.active_stream.push(np.concatenate([silence(), chord, silence()]))
    qtbot.waitUntil(lambda: not mic_scene.session.is_waiting, timeout=5000)
    assert mic_scene.session.stats().hand(HAND_RIGHT).hits == 1
