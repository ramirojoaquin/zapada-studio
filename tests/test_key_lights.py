"""Iluminar teclas (COMP-09) con un backend MIDI falso: solo sale por el puerto elegido, por el canal de guía, apaga a
tiempo y no manda nada sin salida elegida. Sin puertos reales."""
from __future__ import annotations

import numpy as np
import pytest
from test_midi_io import FakeBackend
from test_wait_session import NOTES, OUTPUT_PORT, Scene

from zapada.app.player.input_services import MidiService
from zapada.app.work.key_lights import DEFAULT_GUIDE_CHANNEL, KeyLightScheduler, guide_wire_channel
from zapada.app.work.wait_mode import HandChoice
from zapada.app.work.wait_session import WaitSession
from zapada.audio.midi_io import NoteEvent


def build_scheduler(choice: HandChoice = HandChoice.RIGHT) -> KeyLightScheduler:
    ordered = sorted(NOTES, key=lambda note: (note["start"], note["pitch"]))
    hands = np.array([1 if note["hand"] == "R" else 2 for note in ordered], dtype=np.int8)
    return KeyLightScheduler(np.array([note["start"] for note in ordered]), np.array([note["end"] for note in ordered]),
                             np.array([note["pitch"] for note in ordered]),
                             np.array([note["velocity"] for note in ordered]), hands, choice)


def lights_sent(scene: Scene, wire_channel: int) -> list[list[int]]:
    return [message for port, message in scene.backend.sent if port == OUTPUT_PORT and message[0] & 0x0F == wire_channel
            and message[0] & 0xF0 in (0x80, 0x90)]


@pytest.fixture
def scene(qtbot):
    scene = Scene(output="Salida de prueba:Salida de prueba")
    yield scene
    scene.session.set_lights_enabled(False)
    scene.session.set_enabled(False)


def test_el_canal_de_la_interfaz_es_el_del_cable_menos_uno() -> None:
    assert [guide_wire_channel(channel) for channel in (1, 2, 16)] == [0, 1, 15]
    assert guide_wire_channel(0) == 0 and guide_wire_channel(99) == 15


def test_prende_las_notas_de_la_mano_que_se_practica_y_las_apaga_al_terminar() -> None:
    lights = build_scheduler(HandChoice.RIGHT)
    assert lights.update(0.5, 0) == []
    assert [(event.is_on, event.pitch) for event in lights.update(1.0, 0)] == [(True, 60)]
    assert lights.update(1.5, 0) == []  # no repite lo que ya está prendido
    assert [(event.is_on, event.pitch) for event in lights.update(1.9, 0)] == [(False, 60)]
    assert [(event.is_on, event.pitch) for event in lights.update(2.0, 0)] == [(True, 64), (True, 67)]
    assert sorted(lights.lit_pitches()) == [64, 67]


def test_sigue_el_instante_del_reloj_aunque_la_reproduccion_este_parada() -> None:
    lights = build_scheduler(HandChoice.RIGHT)
    lights.update(2.2, 0)
    assert lights.update(2.2, 0) == []
    assert sorted(lights.lit_pitches()) == [64, 67]


def test_la_transposicion_mueve_las_luces_y_silenciar_apaga_todo() -> None:
    lights = build_scheduler(HandChoice.RIGHT)
    assert [event.pitch for event in lights.update(1.0, 2)] == [62]
    assert lights.silence() == [NoteEvent(False, 62, 0)]
    assert lights.lit_pitches() == set()


def test_ambas_manos_prenden_todas_las_notas() -> None:
    lights = build_scheduler(HandChoice.BOTH)
    assert sorted(event.pitch for event in lights.update(1.0, 0)) == [48, 60]


def test_por_omision_esta_apagado_y_no_se_abre_ningun_puerto(scene) -> None:
    assert scene.session.is_lighting is False
    assert scene.session.guide_channel == DEFAULT_GUIDE_CHANNEL
    scene.controller.play_to(1.2)
    scene.session.on_tick()
    assert scene.backend.sent == []


def test_las_luces_salen_solo_por_el_puerto_y_el_canal_de_guia(scene) -> None:
    scene.session.set_hand_choice(HandChoice.RIGHT)
    scene.session.set_guide_channel(4)
    scene.session.set_lights_enabled(True)
    scene.controller.clock.position = 1.2
    scene.session.on_tick()
    assert lights_sent(scene, 3) == [[0x93, 60, 80]]
    assert all(port == OUTPUT_PORT for port, _message in scene.backend.sent)
    scene.controller.clock.position = 1.9
    scene.session.on_tick()
    assert lights_sent(scene, 3)[-1] == [0x83, 60, 0]
    scene.session.set_lights_enabled(False)
    assert any(message[0] == 0xB3 and message[1] == 123 for _port, message in scene.backend.sent)


def test_cambiar_el_canal_apaga_lo_prendido_en_el_anterior(scene) -> None:
    scene.session.set_hand_choice(HandChoice.RIGHT)
    scene.session.set_lights_enabled(True)
    scene.controller.clock.position = 1.2
    scene.session.on_tick()
    scene.session.set_guide_channel(7)
    scene.session.on_tick()
    assert lights_sent(scene, 0) == [[0x90, 60, 80], [0x80, 60, 0]]
    assert lights_sent(scene, 6) == [[0x96, 60, 80]]


def test_las_luces_siguen_prendidas_mientras_el_modo_espera_detiene_la_reproduccion(scene, qtbot) -> None:
    scene.session.set_hand_choice(HandChoice.RIGHT)
    scene.session.set_lights_enabled(True)
    scene.session.set_enabled(True)
    scene.controller.play_to(2.0)
    scene.session.on_tick()
    assert scene.controller.clock.is_playing is False
    assert [message for message in lights_sent(scene, 0) if message[0] == 0x90 and message[1] in (64, 67)]
    scene.controller.clock.position = 2.0
    scene.session.on_tick()
    assert not [message for message in lights_sent(scene, 0) if message[0] == 0x80 and message[1] in (64, 67)]


def test_sin_salida_elegida_no_se_manda_nada_ni_se_abre_un_puerto(qtbot) -> None:
    sin_salida = Scene(output="")
    sin_salida.session.set_hand_choice(HandChoice.RIGHT)
    sin_salida.session.set_lights_enabled(True)
    sin_salida.controller.clock.position = 1.2
    sin_salida.session.on_tick()
    assert sin_salida.backend.sent == []
    sin_salida.session.set_lights_enabled(False)
    assert sin_salida.backend.sent == []


def test_con_dos_salidas_solo_se_usa_la_elegida(qtbot) -> None:
    backend = FakeBackend([], ["Otra:Otra 31:0", OUTPUT_PORT])
    midi = MidiService(lambda: backend)
    midi.configure("", "Salida de prueba:Salida de prueba")
    session = WaitSession(Scene(output="").controller, midi)
    session.set_notes(Scene(output="").index)
    session.set_hand_choice(HandChoice.RIGHT)
    session.set_lights_enabled(True)
    session.controller.clock.position = 1.2
    session.on_tick()
    assert backend.sent and {port for port, _message in backend.sent} == {OUTPUT_PORT}
    session.set_lights_enabled(False)
