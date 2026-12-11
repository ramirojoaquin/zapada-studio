"""MIDI input and output without Qt: lists the ports, opens the chosen one, picks a keyboard by itself when there is
only one and survives being unplugged and plugged back in (error with a code and reconnection).

The backend (python-rtmidi) stays behind `MidiBackend` so everything can be tested with a fake one. The input messages
arrive by callback from rtmidi's thread: whoever consumes them (the Qt adapter) passes them to the interface thread."""
from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Protocol

from zapada.errors import CodedError, ErrorInfo

logger = logging.getLogger(__name__)

AUTO_PORT = "auto"
NO_PORT = ""
NOTE_OFF = 0x80
NOTE_ON = 0x90
CONTROL_CHANGE = 0xB0
ALL_NOTES_OFF = 123
SUSTAIN_CONTROLLER = 64
# from this value the pedal sustains; below it releases (half pedal travels whole in PedalEvent)
SUSTAIN_THRESHOLD = 64
# Clients that are never listed nor chosen by themselves: the activity monitor connected to the real piano.
HIDDEN_PORT_PREFIXES = ("aw-watcher",)
# Ports that exist on every machine but are not a keyboard: they are not chosen by themselves.
NOT_KEYBOARD_PREFIXES = ("Midi Through", "RtMidi", "Client-")
_ADDRESS_SUFFIX = re.compile(r"\s+\d+:\d+$")


@dataclass(frozen=True)
class NoteEvent:
    """A keyboard note. `received_at` (monotonic clock) is when the message reached rtmidi's callback, before waiting
    for the interface thread's turn: the chord is measured with that instant and not with that of its handling, which
    depends on how busy the interface is. It does not count for equality."""

    is_on: bool
    pitch: int
    velocity: int
    received_at: float | None = field(default=None, compare=False)


@dataclass(frozen=True)
class PedalEvent:
    """Sustain pedal (CC64) with its value from 0 to 127: 0 up, 127 fully down and whatever is in between, half
    pedal."""

    value: int

    @property
    def is_down(self) -> bool:
        return self.value >= SUSTAIN_THRESHOLD


def parse_message(message: list[int] | tuple[int, ...]) -> NoteEvent | PedalEvent | None:
    """Note or sustain pedal of a MIDI message; any other message (clock, other controls) is None."""
    if len(message) < 3:
        return None
    kind = message[0] & 0xF0
    if kind == CONTROL_CHANGE:
        return PedalEvent(message[2]) if message[1] == SUSTAIN_CONTROLLER else None
    if kind == NOTE_ON and message[2] > 0:
        return NoteEvent(True, message[1], message[2])
    if kind in (NOTE_OFF, NOTE_ON):
        return NoteEvent(False, message[1], message[2])
    return None


class SustainTracker:
    """Applies the pedal to the notes arriving from the keyboard: with the pedal down, releasing a key does not turn
    the note off until the pedal is released (or until it is played again). Pure logic, without threads or ports."""

    def __init__(self) -> None:
        self._level = 0
        self._sustained: set[int] = set()

    @property
    def is_pedal_down(self) -> bool:
        return self._level >= SUSTAIN_THRESHOLD

    def process(self, event: NoteEvent | PedalEvent) -> list[NoteEvent]:
        """The notes that actually change state because of this message."""
        if isinstance(event, PedalEvent):
            was_down = self.is_pedal_down
            self._level = event.value
            if not (was_down and not self.is_pedal_down):
                return []
            released = [NoteEvent(False, pitch, 0) for pitch in sorted(self._sustained)]
            self._sustained.clear()
            return released
        if event.is_on:
            self._sustained.discard(event.pitch)
            return [event]
        if self.is_pedal_down:
            self._sustained.add(event.pitch)
            return []
        return [event]

    def reset(self) -> None:
        self._level = 0
        self._sustained.clear()


def note_message(event: NoteEvent, channel: int = 0) -> list[int]:
    return [(NOTE_ON if event.is_on else NOTE_OFF) | channel, event.pitch, event.velocity if event.is_on else 0]


def all_notes_off_message(channel: int = 0) -> list[int]:
    return [CONTROL_CHANGE | channel, ALL_NOTES_OFF, 0]


def port_identity(name: str) -> str:
    """The port name without the ALSA address ("24:0"), which changes when the device is plugged back in."""
    return _ADDRESS_SUFFIX.sub("", name)


def is_visible_port(name: str) -> bool:
    return not name.startswith(HIDDEN_PORT_PREFIXES)


def is_keyboard_candidate(name: str) -> bool:
    return is_visible_port(name) and not name.startswith(NOT_KEYBOARD_PREFIXES)


class MidiInputHandle(Protocol):
    def close(self) -> None: ...


class MidiOutputHandle(Protocol):
    def send(self, message: list[int]) -> None: ...

    def close(self) -> None: ...


class MidiBackend(Protocol):
    def input_ports(self) -> list[str]: ...

    def output_ports(self) -> list[str]: ...

    def open_input(self, name: str, callback: Callable[[list[int]], None]) -> MidiInputHandle: ...

    def open_output(self, name: str) -> MidiOutputHandle: ...


class _RtInput:
    def __init__(self, port, callback: Callable[[list[int]], None]) -> None:
        self._port = port
        self._port.set_callback(lambda event, _data=None: callback(list(event[0])))

    def close(self) -> None:
        self._port.cancel_callback()
        self._port.close_port()
        self._port.delete()


class _RtOutput:
    def __init__(self, port) -> None:
        self._port = port

    def send(self, message: list[int]) -> None:
        self._port.send_message(message)

    def close(self) -> None:
        self._port.close_port()
        self._port.delete()


class RtMidiBackend:
    """python-rtmidi with the ALSA API, JACK or whichever the wheel brings."""

    def __init__(self) -> None:
        try:
            import rtmidi
        except ImportError as error:
            raise CodedError("midi-unavailable", str(error)) from error
        self._rtmidi = rtmidi

    def _create_client(self, client_type: Callable, name: str):
        """A MidiIn or MidiOut client. Creating it opens the system's MIDI driver, which may be missing (a Linux
        without the ALSA sequencer, snd-seq): then MIDI is unavailable, not an error of the interface."""
        try:
            return client_type(name=name)
        except self._rtmidi.SystemError as error:
            raise CodedError("midi-unavailable", str(error)) from error

    def input_ports(self) -> list[str]:
        probe = self._create_client(self._rtmidi.MidiIn, "Zapada Studio probe")
        try:
            return list(probe.get_ports())
        finally:
            probe.delete()

    def output_ports(self) -> list[str]:
        probe = self._create_client(self._rtmidi.MidiOut, "Zapada Studio probe")
        try:
            return list(probe.get_ports())
        finally:
            probe.delete()

    def open_input(self, name: str, callback: Callable[[list[int]], None]) -> MidiInputHandle:
        port = self._create_client(self._rtmidi.MidiIn, "Zapada Studio input")
        port.ignore_types(sysex=True, timing=True, active_sense=True)
        try:
            port.open_port(self._index_of(port.get_ports(), name, "midi-input-open-failed"))
        except (self._rtmidi.SystemError, self._rtmidi.InvalidPortError) as error:
            port.delete()
            raise CodedError("midi-input-open-failed", str(error), port=port_identity(name)) from error
        except CodedError:
            port.delete()
            raise
        return _RtInput(port, callback)

    def open_output(self, name: str) -> MidiOutputHandle:
        port = self._create_client(self._rtmidi.MidiOut, "Zapada Studio output")
        try:
            port.open_port(self._index_of(port.get_ports(), name, "midi-output-open-failed"))
        except (self._rtmidi.SystemError, self._rtmidi.InvalidPortError) as error:
            port.delete()
            raise CodedError("midi-output-open-failed", str(error), port=port_identity(name)) from error
        except CodedError:
            port.delete()
            raise
        return _RtOutput(port)

    @staticmethod
    def _index_of(ports: list[str], name: str, code: str) -> int:
        for index, candidate in enumerate(ports):
            if candidate == name:
                return index
        raise CodedError(code, "", port=port_identity(name))


def list_ports(backend: MidiBackend | None = None) -> tuple[list[str], list[str]]:
    """Visible input and output ports, only to list them (it opens none). Without MIDI, CodedError."""
    backend = backend or RtMidiBackend()
    return ([name for name in backend.input_ports() if is_visible_port(name)],
            [name for name in backend.output_ports() if is_visible_port(name)])


class MidiIO:
    """The two ports the app uses. `input_choice` and `output_choice` are AUTO_PORT, NO_PORT or a port's name (without
    address); `refresh()` reconciles what is chosen with what is connected and is called by a timer. The output is never
    chosen by itself: it sends notes to a real device and only does so if the user chose it."""

    def __init__(self, backend: MidiBackend, on_note: Callable[[NoteEvent], None],
                 on_pedal: Callable[[PedalEvent], None] | None = None) -> None:
        self._backend = backend
        self._on_note = on_note
        self._on_pedal = on_pedal
        self._sustain = SustainTracker()
        self._channels_sent: set[int] = {0}
        self.input_choice = AUTO_PORT
        self.output_choice = NO_PORT
        self.input_name = ""
        self.output_name = ""
        self.input_error = ErrorInfo()
        self.output_error = ErrorInfo()
        self._input: MidiInputHandle | None = None
        self._output: MidiOutputHandle | None = None

    def list_inputs(self) -> list[str]:
        return [name for name in self._backend.input_ports() if is_visible_port(name)]

    def list_outputs(self) -> list[str]:
        return [name for name in self._backend.output_ports() if is_visible_port(name)]

    def choose(self, input_choice: str, output_choice: str) -> None:
        """Applies the choice: closes what is open and reconciles again."""
        self.input_choice = input_choice
        self.output_choice = output_choice
        self._close_input()
        self._close_output()
        self.input_error = ErrorInfo()
        self.output_error = ErrorInfo()
        self.refresh()

    def refresh(self) -> bool:
        """Checks the connected ports: opens the chosen one if it appeared and closes with an error the one that
        disappeared. Returns True if the state changed (port opened, closed or error)."""
        before = (self.input_name, self.output_name, self.input_error, self.output_error)
        try:
            inputs = self.list_inputs()
            outputs = self.list_outputs()
        except CodedError as error:
            self.input_error = self.output_error = error.info
            return before != (self.input_name, self.output_name, self.input_error, self.output_error)
        self._reconcile("input", inputs)
        self._reconcile("output", outputs)
        return before != (self.input_name, self.output_name, self.input_error, self.output_error)

    def _wanted(self, choice: str, available: list[str], is_auto_allowed: bool) -> str | None:
        if choice == NO_PORT:
            return None
        if choice == AUTO_PORT:
            if not is_auto_allowed:
                return None
            candidates = [name for name in available if is_keyboard_candidate(name)]
            return candidates[0] if len(candidates) == 1 else None
        for name in available:
            if port_identity(name) == choice:
                return name
        return None

    def _reconcile(self, kind: str, available: list[str]) -> None:
        """Brings the port of one direction ("input" or "output") in line with the user's choice and what is plugged
        in: closes a vanished port with an error, opens the wanted one, and keeps the error of a missing choice."""
        name = getattr(self, f"{kind}_name")
        choice = getattr(self, f"{kind}_choice")
        if getattr(self, f"_{kind}") is not None and name not in available:
            lost = port_identity(name)
            getattr(self, f"_close_{kind}")()
            setattr(self, f"{kind}_error", ErrorInfo(f"midi-{kind}-lost", {"port": lost}))
            logger.warning("MIDI %s port lost: %s", kind, lost)
        wanted = self._wanted(choice, available, kind == "input")
        if getattr(self, f"_{kind}") is not None and wanted == getattr(self, f"{kind}_name"):
            return
        if wanted is None:
            if choice not in (AUTO_PORT, NO_PORT) and not getattr(self, f"{kind}_error"):
                setattr(self, f"{kind}_error", ErrorInfo(f"midi-{kind}-missing", {"port": choice}))
            return
        try:
            opened = (self._backend.open_input(wanted, self._deliver) if kind == "input"
                      else self._backend.open_output(wanted))
        except CodedError as error:
            setattr(self, f"{kind}_error", error.info)
            logger.error("Could not open the MIDI %s: %s", kind, error.info)
            return
        setattr(self, f"_{kind}", opened)
        setattr(self, f"{kind}_name", wanted)
        setattr(self, f"{kind}_error", ErrorInfo())

    def _deliver(self, message: list[int]) -> None:
        received_at = time.monotonic()
        event = parse_message(message)
        if event is None:
            return
        if isinstance(event, PedalEvent) and self._on_pedal is not None:
            self._on_pedal(event)
        for note in self._sustain.process(event):
            self._on_note(replace(note, received_at=received_at))

    def has_output(self) -> bool:
        return self._output is not None

    def send(self, event: NoteEvent, channel: int = 0) -> None:
        """Sends a note to the open output, on the requested channel (0 to 15); without an output it does nothing. A
        send failure closes the output with an error so `refresh()` reopens it."""
        if self._output is None:
            return
        self._channels_sent.add(channel)
        try:
            self._output.send(note_message(event, channel))
        except (OSError, RuntimeError, SystemError) as error:
            lost = port_identity(self.output_name)
            self._close_output()
            self.output_error = ErrorInfo("midi-output-lost", {"port": lost}, str(error))
            logger.error("MIDI send to %s failed: %s", lost, error)

    def silence_output(self) -> None:
        """Turns off all the notes on the output, on each channel something was sent on (pause cut, jump or close)."""
        if self._output is None:
            return
        try:
            for channel in sorted(self._channels_sent):
                self._output.send(all_notes_off_message(channel))
        except (OSError, RuntimeError, SystemError) as error:
            logger.error("MIDI all notes off failed: %s", error)

    def _close_input(self) -> None:
        if self._input is not None:
            self._input.close()
        self._input = None
        self.input_name = ""
        self._sustain.reset()

    def _close_output(self) -> None:
        if self._output is not None:
            self.silence_output()
            self._output.close()
        self._output = None
        self.output_name = ""

    def close(self) -> None:
        self._close_input()
        self._close_output()
