"""MIDI without hardware: a fake backend replaces rtmidi."""
import sys
import time

import pytest

from zapada.audio.midi_io import (
    AUTO_PORT,
    MidiIO,
    NoteEvent,
    PedalEvent,
    RtMidiBackend,
    SustainTracker,
    list_ports,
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


def test_parses_note_messages():
    assert parse_message([0x90, 60, 100]) == NoteEvent(True, 60, 100)
    assert parse_message([0x90, 60, 0]) == NoteEvent(False, 60, 0)
    assert parse_message([0x80, 60, 40]) == NoteEvent(False, 60, 40)
    assert parse_message([0xB0, 64, 127]) == PedalEvent(127)
    assert parse_message([0xB0, 64, 40]) == PedalEvent(40)
    assert parse_message([0xB3, 64, 0]) == PedalEvent(0)
    assert parse_message([0xB0, 7, 100]) is None
    assert note_message(NoteEvent(True, 61, 70)) == [0x90, 61, 70]


def test_it_picks_the_only_keyboard_by_itself_and_hides_the_monitor():
    backend = FakeBackend(["Midi Through:Midi Through Port-0 14:0", "aw-watcher-midi:input 128:0",
                           "Mi Teclado:Mi Teclado MIDI 1 24:0"])
    received = []
    midi = MidiIO(backend, received.append)
    assert midi.list_inputs() == ["Midi Through:Midi Through Port-0 14:0", "Mi Teclado:Mi Teclado MIDI 1 24:0"]
    midi.choose(AUTO_PORT, "")
    assert midi.input_name == "Mi Teclado:Mi Teclado MIDI 1 24:0"
    backend.callbacks[midi.input_name]([0x90, 62, 90])
    assert received == [NoteEvent(True, 62, 90)]


def test_each_note_carries_the_instant_the_message_arrived():
    backend = FakeBackend(["Mi Teclado:Mi Teclado MIDI 1 24:0"])
    received = []
    midi = MidiIO(backend, received.append)
    midi.choose(AUTO_PORT, "")
    before = time.monotonic()
    backend.callbacks[midi.input_name]([0x90, 62, 90])
    after = time.monotonic()
    assert before <= received[0].received_at <= after


def test_with_two_keyboards_it_does_not_choose_by_itself():
    midi = MidiIO(FakeBackend(["A:A 20:0", "B:B 21:0"]), lambda _e: None)
    midi.choose(AUTO_PORT, "")
    assert midi.input_name == "" and not midi.input_error


def test_unplugging_gives_a_coded_error_and_reconnects_on_return():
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


def test_failing_to_open_ends_as_a_coded_error():
    backend = FakeBackend(["Mi Teclado:Mi Teclado MIDI 1 24:0"])
    backend.fails = True
    midi = MidiIO(backend, lambda _e: None)
    midi.choose(AUTO_PORT, "")
    assert midi.input_error.code == "midi-input-open-failed" and midi.input_name == ""


def test_the_output_is_never_chosen_on_its_own_and_only_sends_to_the_chosen_one():
    backend = FakeBackend(outputs=["Piano:Piano 24:0", "Otro:Otro 30:0"])
    midi = MidiIO(backend, lambda _e: None)
    midi.choose(AUTO_PORT, "")
    midi.send(NoteEvent(True, 60, 80))
    assert not midi.has_output() and backend.sent == []
    midi.choose("", "Otro:Otro")
    midi.send(NoteEvent(True, 60, 80))
    assert backend.sent == [("Otro:Otro 30:0", [0x90, 60, 80])]


def test_the_half_pedal_travels_whole_and_sustains_from_64():
    assert PedalEvent(127).is_down and PedalEvent(64).is_down
    assert not PedalEvent(63).is_down and not PedalEvent(0).is_down


def test_the_pedal_sustains_the_notes_until_released():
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


def test_playing_a_sustained_note_again_removes_it_from_the_sustained_ones():
    tracker = SustainTracker()
    tracker.process(PedalEvent(127))
    tracker.process(NoteEvent(True, 60, 90))
    tracker.process(NoteEvent(False, 60, 0))
    tracker.process(NoteEvent(True, 60, 70))
    assert tracker.process(PedalEvent(0)) == []


def test_the_fake_keyboard_sends_pedal_and_the_notes_sustain_until_released():
    backend = FakeBackend(["Mi Teclado:Mi Teclado MIDI 1 24:0"])
    notes, pedals = [], []
    midi = MidiIO(backend, notes.append, pedals.append)
    midi.choose(AUTO_PORT, "")
    entry = backend.callbacks[midi.input_name]
    entry([0xB0, 64, 127])
    entry([0x90, 60, 90])
    entry([0x80, 60, 0])
    assert notes == [NoteEvent(True, 60, 90)]
    entry([0xB0, 64, 0])
    assert notes == [NoteEvent(True, 60, 90), NoteEvent(False, 60, 0)]
    assert pedals == [PedalEvent(127), PedalEvent(0)]


def test_the_output_sends_on_the_requested_channel_and_turns_off_each_used_channel():
    backend = FakeBackend([], ["Salida:Salida 30:0"])
    midi = MidiIO(backend, lambda _e: None)
    midi.choose("", "Salida:Salida")
    midi.send(NoteEvent(True, 60, 80), channel=4)
    midi.silence_output()
    assert ("Salida:Salida 30:0", [0x94, 60, 80]) in backend.sent
    assert ("Salida:Salida 30:0", [0xB4, 123, 0]) in backend.sent
    assert ("Salida:Salida 30:0", [0xB0, 123, 0]) in backend.sent


def test_without_a_chosen_output_nothing_is_sent_and_none_is_opened():
    backend = FakeBackend([], ["Salida:Salida 30:0"])
    midi = MidiIO(backend, lambda _e: None)
    midi.choose("", "")
    midi.send(NoteEvent(True, 60, 80), channel=4)
    assert backend.sent == [] and not midi.has_output()


class MissingDriverRtMidi:
    """python-rtmidi on a Linux without the ALSA sequencer: creating any client fails in the driver."""

    class SystemError(Exception):
        pass

    class InvalidPortError(Exception):
        pass

    @classmethod
    def MidiIn(cls, name: str):
        raise cls.SystemError("MidiInAlsa::initialize: error creating ALSA sequencer client object.")

    @classmethod
    def MidiOut(cls, name: str):
        raise cls.SystemError("MidiOutAlsa::initialize: error creating ALSA sequencer client object.")


def test_without_a_midi_driver_midi_is_unavailable_and_listing_says_so(monkeypatch):
    monkeypatch.setitem(sys.modules, "rtmidi", MissingDriverRtMidi)
    backend = RtMidiBackend()
    with pytest.raises(CodedError) as caught:
        list_ports(backend)
    assert caught.value.info.code == "midi-unavailable"
    io = MidiIO(backend, lambda _event: None)
    io.choose(AUTO_PORT, "")
    assert io.input_error.code == "midi-unavailable" and io.input_name == ""
    with pytest.raises(CodedError) as caught:
        backend.open_input("Keyboard", lambda _message: None)
    assert caught.value.info.code == "midi-unavailable"
