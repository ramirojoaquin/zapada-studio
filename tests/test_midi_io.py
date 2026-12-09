"""MIDI sin hardware: un backend falso reemplaza a rtmidi."""
import time

from zapada.audio.midi_io import (
    AUTO_PORT,
    MidiIO,
    NoteEvent,
    PedalEvent,
    SustainTracker,
    note_message,
    parse_message,
    port_identity,
)
from zapada.errors import CodedError


class FakeInput:
    def __init__(self, backend, name):
        self.backend, self.name = backend, name

    def close(self):
        self.backend.opened_inputs.remove(self.name)


class FakeOutput:
    def __init__(self, backend, name):
        self.backend, self.name = backend, name

    def send(self, message):
        self.backend.sent.append((self.name, message))

    def close(self):
        pass


class FakeBackend:
    def __init__(self, inputs=(), outputs=()):
        self.inputs, self.outputs = list(inputs), list(outputs)
        self.opened_inputs, self.sent, self.callbacks = [], [], {}
        self.fails = False

    def input_ports(self):
        return list(self.inputs)

    def output_ports(self):
        return list(self.outputs)

    def open_input(self, name, callback):
        if self.fails:
            raise CodedError("midi-input-open-failed", "boom", port=port_identity(name))
        self.opened_inputs.append(name)
        self.callbacks[name] = callback
        return FakeInput(self, name)

    def open_output(self, name):
        return FakeOutput(self, name)


def test_analiza_mensajes_de_nota():
    assert parse_message([0x90, 60, 100]) == NoteEvent(True, 60, 100)
    assert parse_message([0x90, 60, 0]) == NoteEvent(False, 60, 0)
    assert parse_message([0x80, 60, 40]) == NoteEvent(False, 60, 40)
    assert parse_message([0xB0, 64, 127]) == PedalEvent(127)
    assert parse_message([0xB0, 64, 40]) == PedalEvent(40)
    assert parse_message([0xB3, 64, 0]) == PedalEvent(0)
    assert parse_message([0xB0, 7, 100]) is None
    assert note_message(NoteEvent(True, 61, 70)) == [0x90, 61, 70]


def test_elige_solo_el_unico_teclado_y_oculta_el_monitor():
    backend = FakeBackend(["Midi Through:Midi Through Port-0 14:0", "aw-watcher-midi:input 128:0",
                           "Mi Teclado:Mi Teclado MIDI 1 24:0"])
    recibidas = []
    midi = MidiIO(backend, recibidas.append)
    assert midi.list_inputs() == ["Midi Through:Midi Through Port-0 14:0", "Mi Teclado:Mi Teclado MIDI 1 24:0"]
    midi.choose(AUTO_PORT, "")
    assert midi.input_name == "Mi Teclado:Mi Teclado MIDI 1 24:0"
    backend.callbacks[midi.input_name]([0x90, 62, 90])
    assert recibidas == [NoteEvent(True, 62, 90)]


def test_cada_nota_lleva_el_instante_en_que_llego_el_mensaje():
    backend = FakeBackend(["Mi Teclado:Mi Teclado MIDI 1 24:0"])
    recibidas = []
    midi = MidiIO(backend, recibidas.append)
    midi.choose(AUTO_PORT, "")
    before = time.monotonic()
    backend.callbacks[midi.input_name]([0x90, 62, 90])
    after = time.monotonic()
    assert before <= recibidas[0].received_at <= after


def test_con_dos_teclados_no_elige_solo():
    midi = MidiIO(FakeBackend(["A:A 20:0", "B:B 21:0"]), lambda _e: None)
    midi.choose(AUTO_PORT, "")
    assert midi.input_name == "" and not midi.input_error


def test_desenchufar_da_error_con_codigo_y_al_volver_reconecta():
    backend = FakeBackend(["Mi Teclado:Mi Teclado MIDI 1 24:0"])
    midi = MidiIO(backend, lambda _e: None)
    midi.choose("Mi Teclado:Mi Teclado MIDI 1", "")
    assert midi.input_name
    backend.inputs.clear()
    assert midi.refresh()
    assert midi.input_error.code == "midi-input-lost" and midi.input_name == ""
    backend.inputs.append("Mi Teclado:Mi Teclado MIDI 1 26:0")
    assert midi.refresh()
    assert midi.input_name.endswith("26:0") and not midi.input_error


def test_falla_al_abrir_queda_como_error_con_codigo():
    backend = FakeBackend(["Mi Teclado:Mi Teclado MIDI 1 24:0"])
    backend.fails = True
    midi = MidiIO(backend, lambda _e: None)
    midi.choose(AUTO_PORT, "")
    assert midi.input_error.code == "midi-input-open-failed" and midi.input_name == ""


def test_la_salida_nunca_se_elige_sola_y_solo_manda_a_la_elegida():
    backend = FakeBackend(outputs=["Piano:Piano 24:0", "Otro:Otro 30:0"])
    midi = MidiIO(backend, lambda _e: None)
    midi.choose(AUTO_PORT, "")
    midi.send(NoteEvent(True, 60, 80))
    assert not midi.has_output() and backend.sent == []
    midi.choose("", "Otro:Otro")
    midi.send(NoteEvent(True, 60, 80))
    assert backend.sent == [("Otro:Otro 30:0", [0x90, 60, 80])]


def test_el_medio_pedal_viaja_entero_y_sostiene_desde_64():
    assert PedalEvent(127).is_down and PedalEvent(64).is_down
    assert not PedalEvent(63).is_down and not PedalEvent(0).is_down


def test_el_pedal_sostiene_las_notas_hasta_soltarlo():
    tracker = SustainTracker()
    assert tracker.process(PedalEvent(127)) == []
    assert tracker.process(NoteEvent(True, 60, 90)) == [NoteEvent(True, 60, 90)]
    assert tracker.process(NoteEvent(False, 60, 0)) == []
    assert tracker.process(NoteEvent(True, 64, 80)) == [NoteEvent(True, 64, 80)]
    assert tracker.process(NoteEvent(False, 64, 0)) == []
    assert tracker.process(PedalEvent(100)) == []
    assert tracker.process(PedalEvent(10)) == [NoteEvent(False, 60, 0), NoteEvent(False, 64, 0)]
    assert tracker.process(NoteEvent(True, 62, 80)) == [NoteEvent(True, 62, 80)]
    assert tracker.process(NoteEvent(False, 62, 0)) == [NoteEvent(False, 62, 0)]


def test_volver_a_tocar_una_nota_sostenida_la_saca_de_las_sostenidas():
    tracker = SustainTracker()
    tracker.process(PedalEvent(127))
    tracker.process(NoteEvent(True, 60, 90))
    tracker.process(NoteEvent(False, 60, 0))
    tracker.process(NoteEvent(True, 60, 70))
    assert tracker.process(PedalEvent(0)) == []


def test_el_teclado_falso_manda_pedal_y_las_notas_se_sostienen_hasta_soltarlo():
    backend = FakeBackend(["Mi Teclado:Mi Teclado MIDI 1 24:0"])
    notas, pedales = [], []
    midi = MidiIO(backend, notas.append, pedales.append)
    midi.choose(AUTO_PORT, "")
    entrada = backend.callbacks[midi.input_name]
    entrada([0xB0, 64, 127])
    entrada([0x90, 60, 90])
    entrada([0x80, 60, 0])
    assert notas == [NoteEvent(True, 60, 90)]
    entrada([0xB0, 64, 0])
    assert notas == [NoteEvent(True, 60, 90), NoteEvent(False, 60, 0)]
    assert pedales == [PedalEvent(127), PedalEvent(0)]


def test_la_salida_manda_por_el_canal_pedido_y_apaga_cada_canal_usado():
    backend = FakeBackend([], ["Salida:Salida 30:0"])
    midi = MidiIO(backend, lambda _e: None)
    midi.choose("", "Salida:Salida")
    midi.send(NoteEvent(True, 60, 80), channel=4)
    midi.silence_output()
    assert ("Salida:Salida 30:0", [0x94, 60, 80]) in backend.sent
    assert ("Salida:Salida 30:0", [0xB4, 123, 0]) in backend.sent
    assert ("Salida:Salida 30:0", [0xB0, 123, 0]) in backend.sent


def test_sin_salida_elegida_no_se_manda_nada_ni_se_abre_ninguna():
    backend = FakeBackend([], ["Salida:Salida 30:0"])
    midi = MidiIO(backend, lambda _e: None)
    midi.choose("", "")
    midi.send(NoteEvent(True, 60, 80), channel=4)
    assert backend.sent == [] and not midi.has_output()
