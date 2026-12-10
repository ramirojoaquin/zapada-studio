"""Modo de espera de punta a punta con QTest: un reproductor falso (sin mpv) y un teclado MIDI falso, sin tocar
ningún puerto real. Se prueba que la reproducción para en el acorde, reanuda al tocarlo y que los conteos y las
teclas iluminadas siguen lo que toca el usuario."""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from gpu_raster import render_scene
from PySide6.QtCore import QObject, Signal
from test_midi_io import FakeBackend

from zapada.app.player.input_services import MidiService
from zapada.app.ui import theme
from zapada.app.viewers.note_index import HAND_RIGHT, HandNoteIndex
from zapada.app.viewers.piano.keyboard import FEEDBACK_CORRECT, FEEDBACK_WRONG, KeyboardWidget
from zapada.app.work.panels import PracticePanel
from zapada.app.work.wait_mode import HandChoice
from zapada.app.work.wait_panel import WaitPanel
from zapada.app.work.wait_session import WaitSession
from zapada.audio.midi_io import AUTO_PORT, NoteEvent

KEYBOARD_PORT = "Mi Teclado:Mi Teclado MIDI 1 24:0"
OUTPUT_PORT = "Salida de prueba:Salida de prueba 30:0"
NOTES = [
    {"pitch": 60, "start": 1.0, "end": 1.8, "velocity": 80, "hand": "R"},
    {"pitch": 48, "start": 1.0, "end": 1.8, "velocity": 70, "hand": "L"},
    {"pitch": 64, "start": 2.0, "end": 2.8, "velocity": 80, "hand": "R"},
    {"pitch": 67, "start": 2.0, "end": 2.8, "velocity": 80, "hand": "R"},
    {"pitch": 43, "start": 2.0, "end": 2.8, "velocity": 70, "hand": "L"},
]


class FakeClock:
    def __init__(self):
        self.position = 0.0
        self.is_playing = True

    def now(self):
        return self.position


class FakeController(QObject):
    """Lo que el modo de espera usa del reproductor: señales, reloj, bucle, transposición y órdenes."""

    position_changed = Signal(float)
    pause_changed = Signal(bool)
    loop_changed = Signal(object, object)
    transpose_changed = Signal(int)
    practice_changed = Signal()

    def __init__(self):
        super().__init__()
        self.clock = FakeClock()
        self.loop_start = None
        self.loop_end = None
        self.transpose_semitones = 0
        self.practice = None
        self.is_silenced = False
        self.log = []

    def has_loop(self):
        return self.loop_start is not None and self.loop_end is not None

    def pause(self):
        self.log.append("pause")
        self.clock.is_playing = False
        self.pause_changed.emit(True)

    def resume(self):
        self.log.append("resume")
        self.clock.is_playing = True
        self.pause_changed.emit(False)

    def seek(self, seconds):
        self.log.append(("seek", seconds))
        self.clock.position = seconds
        self.position_changed.emit(seconds)

    def set_silenced(self, is_silenced):
        self.is_silenced = is_silenced

    def play_to(self, seconds):
        self.clock.position = seconds
        self.position_changed.emit(seconds)


class Scene:
    def __init__(self, output=""):
        self.backend = FakeBackend([KEYBOARD_PORT], [OUTPUT_PORT])
        self.controller = FakeController()
        self.midi = MidiService(lambda: self.backend)
        self.midi.configure(AUTO_PORT, output)
        self.index = HandNoteIndex(NOTES)
        self.session = WaitSession(self.controller, self.midi)
        self.session.set_notes(self.index)
        self.pressed_log = []
        self.session.feedback_changed.connect(lambda pressed, expected: self.pressed_log.append((pressed, expected)))
        self.passes = []
        self.session.pass_completed.connect(self.passes.append)

    def play(self, pitch, is_on=True):
        self.backend.callbacks[KEYBOARD_PORT]([0x90 if is_on else 0x80, pitch, 90 if is_on else 0])


@pytest.fixture
def scene(qtbot):
    scene = Scene(output="Salida de prueba:Salida de prueba")
    yield scene
    scene.session.set_enabled(False)


def test_sin_activar_el_modo_no_se_abre_ningun_puerto_ni_se_calla_el_original(scene):
    assert scene.backend.opened_inputs == []
    assert scene.controller.is_silenced is False
    scene.controller.play_to(1.2)
    assert scene.controller.log == []


def test_la_reproduccion_para_en_el_acorde_y_reanuda_al_tocarlo(scene, qtbot):
    scene.session.set_hand_choice(HandChoice.RIGHT)
    scene.session.set_enabled(True)
    assert scene.controller.is_silenced is True
    assert scene.backend.opened_inputs == [KEYBOARD_PORT]
    scene.controller.play_to(0.5)
    assert scene.controller.log == []
    scene.controller.play_to(1.02)
    assert scene.controller.log == ["pause", ("seek", 1.0)]
    assert scene.session.is_waiting
    assert scene.session.tracker.expected_pitches() == {60: HAND_RIGHT}
    scene.controller.log.clear()
    with qtbot.waitSignal(scene.session.stats_changed, timeout=2000):
        scene.play(60)
        qtbot.wait(50)
    assert scene.controller.log == ["resume"]
    assert not scene.session.is_waiting
    assert scene.session.stats().hand(HAND_RIGHT).hits == 1


def test_una_nota_equivocada_cuenta_error_y_no_reanuda(scene, qtbot):
    scene.session.set_hand_choice(HandChoice.RIGHT)
    scene.session.set_enabled(True)
    scene.controller.play_to(1.0)
    scene.controller.log.clear()
    with qtbot.waitSignal(scene.session.stats_changed, timeout=2000):
        scene.play(61)
    assert "resume" not in scene.controller.log and scene.session.is_waiting
    stats = scene.session.stats().hand(HAND_RIGHT)
    assert (stats.hits, stats.wrong) == (0, 1)
    assert scene.pressed_log[-1][0] == {61: FEEDBACK_WRONG}
    scene.play(60)
    qtbot.waitUntil(lambda: "resume" in scene.controller.log, timeout=2000)
    assert scene.pressed_log[-1][0] == {61: FEEDBACK_WRONG, 60: FEEDBACK_CORRECT}
    assert scene.session.stats().hand(HAND_RIGHT).accuracy == pytest.approx(50.0)


def test_un_acorde_espera_todas_sus_notas_en_cualquier_orden_y_el_tramo_termina_con_resumen(scene, qtbot):
    scene.session.set_hand_choice(HandChoice.RIGHT)
    scene.session.set_enabled(True)
    scene.controller.play_to(1.0)
    scene.play(60)
    qtbot.waitUntil(lambda: scene.session.stats().hand(HAND_RIGHT).hits == 1, timeout=2000)
    scene.controller.play_to(2.0)
    assert scene.session.tracker.expected_pitches() == {64: HAND_RIGHT, 67: HAND_RIGHT}
    scene.play(67)
    qtbot.waitUntil(lambda: scene.session.stats().hand(HAND_RIGHT).hits == 2, timeout=2000)
    assert scene.session.is_waiting
    assert scene.passes == []
    scene.play(64)
    qtbot.waitUntil(lambda: len(scene.passes) == 1, timeout=2000)
    assert scene.passes[0].hand(HAND_RIGHT).hits == 3
    assert not scene.session.is_waiting


def wait_at_second_chord(scene) -> None:
    scene.session.set_hand_choice(HandChoice.RIGHT)
    scene.session.set_enabled(True)
    scene.controller.play_to(1.0)
    scene.play(60)
    scene.controller.play_to(2.0)
    assert scene.session.tracker.expected_pitches() == {64: HAND_RIGHT, 67: HAND_RIGHT}


def test_un_acorde_tocado_junto_cuenta_en_tiempo_aunque_la_interfaz_atienda_las_notas_tarde(scene, qtbot):
    """El acorde se mide con el instante en que llegó cada nota, no con el de su atención: con la interfaz ocupada
    entre una nota y la otra, dos teclas tocadas a 10 ms siguen siendo un acorde en tiempo."""
    wait_at_second_chord(scene)
    scene.midi.note_received.emit(NoteEvent(True, 64, 90, received_at=500.000))
    qtbot.wait(120)
    scene.midi.note_received.emit(NoteEvent(True, 67, 90, received_at=500.010))
    assert not scene.session.is_waiting
    assert scene.session.stats().hand(HAND_RIGHT).chords_ok == 2


def test_un_acorde_con_notas_muy_separadas_no_cuenta_en_tiempo_aunque_se_atiendan_juntas(scene):
    wait_at_second_chord(scene)
    scene.midi.note_received.emit(NoteEvent(True, 64, 90, received_at=500.000))
    scene.midi.note_received.emit(NoteEvent(True, 67, 90, received_at=500.200))
    assert not scene.session.is_waiting
    hand = scene.session.stats().hand(HAND_RIGHT)
    assert (hand.chords_ok, hand.chords_total) == (1, 2)


def test_la_otra_mano_sale_por_la_salida_elegida_y_espera_al_acorde(scene, qtbot):
    scene.session.set_hand_choice(HandChoice.RIGHT)
    scene.session.set_enabled(True)
    scene.controller.clock.position = 0.5
    scene.session.on_tick()
    for position in (0.9, 1.0):
        scene.controller.clock.position = position
        scene.session.on_tick()
    assert scene.backend.sent == []
    scene.controller.play_to(1.0)
    scene.play(60)
    qtbot.waitUntil(lambda: scene.session.stats().hand(HAND_RIGHT).hits == 1, timeout=2000)
    scene.controller.clock.position = 1.1
    scene.session.on_tick()
    assert (OUTPUT_PORT, [0x90, 48, 70]) in scene.backend.sent
    scene.session.set_enabled(False)
    assert (OUTPUT_PORT, [0xB0, 123, 0]) in scene.backend.sent


def test_la_transposicion_cambia_la_altura_esperada(scene):
    scene.session.set_hand_choice(HandChoice.RIGHT)
    scene.session.set_enabled(True)
    scene.controller.transpose_semitones = 2
    scene.controller.transpose_changed.emit(2)
    scene.controller.play_to(1.0)
    assert scene.session.tracker.expected_pitches() == {62: HAND_RIGHT}


def test_dentro_de_un_loop_solo_cuentan_sus_acordes(scene, qtbot):
    scene.session.set_hand_choice(HandChoice.RIGHT)
    scene.session.set_enabled(True)
    scene.controller.loop_start, scene.controller.loop_end = 1.9, 3.0
    scene.controller.loop_changed.emit(1.9, 3.0)
    scene.controller.play_to(1.95)
    assert scene.controller.log == []
    scene.controller.play_to(2.0)
    assert scene.session.tracker.expected_pitches() == {64: HAND_RIGHT, 67: HAND_RIGHT}


def test_reanudar_a_mano_mientras_se_espera_vuelve_a_pausar(scene):
    scene.session.set_hand_choice(HandChoice.RIGHT)
    scene.session.set_enabled(True)
    scene.controller.play_to(1.0)
    scene.controller.log.clear()
    scene.controller.resume()
    assert scene.controller.log == ["resume", "pause"]


def test_apagar_el_modo_devuelve_el_sonido_y_cierra_los_puertos(scene):
    scene.session.set_enabled(True)
    assert scene.backend.opened_inputs
    scene.session.set_enabled(False)
    assert scene.controller.is_silenced is False
    assert scene.backend.opened_inputs == []
    assert scene.pressed_log[-1] == ({}, {})


def test_el_teclado_ilumina_acierto_error_y_espera_con_los_colores_del_tema():
    widget = KeyboardWidget()
    widget.resize(1040, 100)
    widget.set_geometry_mode("full")
    widget.set_feedback({60: FEEDBACK_CORRECT, 59: FEEDBACK_WRONG}, {64: HAND_RIGHT})
    lit = widget._lit_keys(0.0)
    assert lit[60] == (FEEDBACK_CORRECT, 1.0) and lit[59] == (FEEDBACK_WRONG, 1.0)
    assert lit[64][0] == HAND_RIGHT and 0.2 < lit[64][1] < 1.0
    image = render_scene(widget)
    geometry = widget.key_geometry()
    correct = image.pixelColor(int(geometry.key(60).center), 90)
    wrong = image.pixelColor(int(geometry.key(59).center), 90)
    assert correct.green() > correct.red() and abs(correct.hue() - theme.SUCCESS.hue()) < 15
    assert wrong.red() > wrong.green() and abs(wrong.hue() - theme.DANGER.hue()) < 15
    widget.set_feedback({}, {})
    assert widget._lit_keys(0.0) == {}


def test_el_panel_muestra_conteos_resumen_y_se_reinicia(scene, qtbot):
    panel = PracticePanel(scene.controller)
    wait_panel = WaitPanel(scene.session)
    panel.add_section(wait_panel)
    qtbot.addWidget(panel)
    wait_panel.hand_combo.setCurrentIndex(wait_panel.hand_combo.findData(HandChoice.RIGHT))
    wait_panel.toggle_button.click()
    assert scene.session.is_enabled and scene.session.hand_choice == HandChoice.RIGHT
    scene.controller.play_to(1.0)
    scene.play(61)
    scene.play(60)
    qtbot.waitUntil(lambda: "1 hits, 1 wrong, 50 %" in wait_panel.stats_label.text(), timeout=2000)
    scene.controller.play_to(2.0)
    for pitch in (64, 67):
        scene.play(pitch)
    qtbot.waitUntil(lambda: "Section done" in wait_panel.summary_label.text(), timeout=2000)
    folder = os.environ.get("ZAPADA_PNG_DIR")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        panel.resize(340, 640)
        panel.grab().save(str(Path(folder) / "practice-panel.png"))
    wait_panel.reset_button.click()
    assert scene.session.stats().is_empty() and wait_panel.summary_label.text() == ""
    wait_panel.toggle_button.click()
    assert not scene.session.is_enabled


def test_con_dos_teclados_el_panel_avisa_que_no_hay_ninguno_elegido(qtbot):
    backend = FakeBackend(["A:A 20:0", "B:B 21:0"])
    controller = FakeController()
    midi = MidiService(lambda: backend)
    session = WaitSession(controller, midi)
    session.set_notes(HandNoteIndex(NOTES))
    wait_panel = WaitPanel(session)
    qtbot.addWidget(wait_panel)
    session.set_enabled(True)
    assert "No MIDI keyboard" in wait_panel.status_label.text()
    session.set_enabled(False)


def test_foto_del_teclado_con_el_feedback(tmp_path):
    folder = os.environ.get("ZAPADA_PNG_DIR")
    if not folder:
        pytest.skip("sin carpeta de capturas")
    widget = KeyboardWidget()
    widget.resize(1040, 120)
    widget.set_geometry_mode("full")
    widget.set_notes(HandNoteIndex(NOTES))
    widget.set_feedback({60: FEEDBACK_CORRECT, 59: FEEDBACK_WRONG}, {64: HAND_RIGHT, 67: HAND_RIGHT})
    Path(folder).mkdir(parents=True, exist_ok=True)
    render_scene(widget, (0.1, 0.1, 0.12, 1.0)).save(str(Path(folder) / "keyboard-feedback.png"))
    assert (Path(folder) / "keyboard-feedback.png").is_file()


def test_el_dialogo_guarda_los_puertos_midi_elegidos(qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings

    from zapada.app.dialogs import settings_dialog as settings_dialog_module
    from zapada.app.dialogs.settings_dialog import SettingsDialog
    from zapada.app.settings import AppSettings

    monkeypatch.setattr(settings_dialog_module, "list_ports", lambda: ([KEYBOARD_PORT], [OUTPUT_PORT]))
    ajustes = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    assert (ajustes.midi_input, ajustes.midi_output) == (AUTO_PORT, "")
    dialogo = SettingsDialog(ajustes)
    assert dialogo.midi_input_combo.findData("Mi Teclado:Mi Teclado MIDI 1") >= 0
    dialogo.midi_input_combo.setCurrentIndex(dialogo.midi_input_combo.findData("Mi Teclado:Mi Teclado MIDI 1"))
    dialogo.midi_output_combo.setCurrentIndex(dialogo.midi_output_combo.findData("Salida de prueba:Salida de prueba"))
    dialogo.save()
    assert ajustes.midi_input == "Mi Teclado:Mi Teclado MIDI 1"
    assert ajustes.midi_output == "Salida de prueba:Salida de prueba"


def test_el_servicio_midi_abre_con_el_primero_cierra_con_el_ultimo_y_solo_abre_la_salida_si_alguien_la_pide(qtbot):
    backend = FakeBackend([KEYBOARD_PORT], [OUTPUT_PORT])
    midi = MidiService(lambda: backend)
    midi.configure(AUTO_PORT, "Salida de prueba:Salida de prueba")
    midi.acquire_input("staff")
    assert midi.is_input_open() and not midi.has_output()
    midi.acquire_input("wait", with_output=True)
    assert midi.has_output()
    midi.release_input("wait")
    assert midi.is_input_open() and not midi.has_output()
    midi.release_input("staff")
    assert not midi.is_input_open() and backend.opened_inputs == []
    midi.release_input("staff")
    assert all(message[1][0] & 0xF0 not in (0x80, 0x90) for message in backend.sent)  # solo el apagado de notas al cerrar
