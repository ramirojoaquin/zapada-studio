"""MIDI sin hardware: un backend falso reemplaza a rtmidi."""
from piano_lab.midi_io import AUTO_PORT, MidiIO, NoteEvent, note_message, parse_message, port_identity
from piano_lab.errors import CodedError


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
    assert parse_message([0xB0, 64, 127]) is None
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
