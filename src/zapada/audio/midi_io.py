"""Entrada y salida MIDI sin Qt: lista los puertos, abre el elegido, elige solo un teclado cuando hay uno solo y
sobrevive a que se desenchufe y se vuelva a enchufar (error con código y reconexión).

El backend (python-rtmidi) queda detrás de `MidiBackend` para poder probar todo con uno falso. Los mensajes de
entrada llegan por callback desde el hilo de rtmidi: quien los consuma (el adaptador Qt) los pasa al hilo de la
interfaz."""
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
SUSTAIN_THRESHOLD = 64  # desde este valor el pedal sostiene; por debajo suelta (el medio pedal viaja entero en PedalEvent)
CHANNEL_COUNT = 16
# Clientes que nunca se listan ni se eligen solos: el monitor de actividad conectado al piano real.
HIDDEN_PORT_PREFIXES = ("aw-watcher",)
# Puertos que existen en toda máquina pero no son un teclado: no se eligen solos.
NOT_KEYBOARD_PREFIXES = ("Midi Through", "RtMidi", "Client-")
_ADDRESS_SUFFIX = re.compile(r"\s+\d+:\d+$")


@dataclass(frozen=True)
class NoteEvent:
    """Una nota del teclado. `received_at` (reloj monótono) es cuándo llegó el mensaje al callback de rtmidi, antes de
    esperar el turno del hilo de la interfaz: el acorde se mide con ese instante y no con el de su atención, que
    depende de lo ocupada que esté la interfaz. No cuenta para la igualdad."""

    is_on: bool
    pitch: int
    velocity: int
    received_at: float | None = field(default=None, compare=False)


@dataclass(frozen=True)
class PedalEvent:
    """Pedal de sostenido (CC64) con su valor de 0 a 127: 0 suelto, 127 a fondo y lo del medio, medio pedal."""

    value: int

    @property
    def is_down(self) -> bool:
        return self.value >= SUSTAIN_THRESHOLD


def parse_message(message: list[int] | tuple[int, ...]) -> NoteEvent | PedalEvent | None:
    """Nota o pedal de sostenido de un mensaje MIDI; cualquier otro mensaje (reloj, otros controles) es None."""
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
    """Aplica el pedal a las notas que llegan del teclado: con el pedal apretado, soltar una tecla no apaga la nota
    hasta que se suelta el pedal (o hasta que se vuelve a tocar). Lógica pura, sin hilos ni puertos."""

    def __init__(self) -> None:
        self._level = 0
        self._sustained: set[int] = set()

    @property
    def is_pedal_down(self) -> bool:
        return self._level >= SUSTAIN_THRESHOLD

    def process(self, event: NoteEvent | PedalEvent) -> list[NoteEvent]:
        """Las notas que de verdad cambian de estado por este mensaje."""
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
    """El nombre del puerto sin la dirección ALSA ("24:0"), que cambia al volver a enchufar el aparato."""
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
    """python-rtmidi con la API de ALSA, JACK o la del sistema que traiga la rueda."""

    def __init__(self) -> None:
        try:
            import rtmidi
        except ImportError as error:
            raise CodedError("midi-unavailable", str(error)) from error
        self._rtmidi = rtmidi

    def input_ports(self) -> list[str]:
        probe = self._rtmidi.MidiIn(name="Zapada Studio probe")
        try:
            return list(probe.get_ports())
        finally:
            probe.delete()

    def output_ports(self) -> list[str]:
        probe = self._rtmidi.MidiOut(name="Zapada Studio probe")
        try:
            return list(probe.get_ports())
        finally:
            probe.delete()

    def open_input(self, name: str, callback: Callable[[list[int]], None]) -> MidiInputHandle:
        port = self._rtmidi.MidiIn(name="Zapada Studio input")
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
        port = self._rtmidi.MidiOut(name="Zapada Studio output")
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
    """Puertos de entrada y de salida visibles, solo para listarlos (no abre ninguno). Sin MIDI, CodedError."""
    backend = backend or RtMidiBackend()
    return ([name for name in backend.input_ports() if is_visible_port(name)],
            [name for name in backend.output_ports() if is_visible_port(name)])


class MidiIO:
    """Los dos puertos que usa la app. `input_choice` y `output_choice` son AUTO_PORT, NO_PORT o el nombre de un
    puerto (sin dirección); `refresh()` reconcilia lo elegido con lo que hay conectado y se llama por reloj.
    La salida nunca se elige sola: manda notas a un aparato real y solo lo hace si el usuario la eligió."""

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
        """Aplica la elección: cierra lo abierto y reconcilia de nuevo."""
        self.input_choice = input_choice
        self.output_choice = output_choice
        self._close_input()
        self._close_output()
        self.input_error = ErrorInfo()
        self.output_error = ErrorInfo()
        self.refresh()

    def refresh(self) -> bool:
        """Revisa los puertos conectados: abre el elegido si apareció y cierra con error el que desapareció.
        Devuelve True si cambió el estado (puerto abierto, cerrado o error)."""
        before = (self.input_name, self.output_name, self.input_error, self.output_error)
        try:
            inputs = self.list_inputs()
            outputs = self.list_outputs()
        except CodedError as error:
            self.input_error = self.output_error = error.info
            return before != (self.input_name, self.output_name, self.input_error, self.output_error)
        self._reconcile_input(inputs)
        self._reconcile_output(outputs)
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

    def _reconcile_input(self, available: list[str]) -> None:
        if self._input is not None and self.input_name not in available:
            lost = port_identity(self.input_name)
            self._close_input()
            self.input_error = ErrorInfo("midi-input-lost", {"port": lost})
            logger.warning("Se perdió el puerto MIDI de entrada %s", lost)
        wanted = self._wanted(self.input_choice, available, True)
        if self._input is not None and wanted == self.input_name:
            return
        if wanted is None:
            if self.input_choice not in (AUTO_PORT, NO_PORT) and not self.input_error:
                self.input_error = ErrorInfo("midi-input-missing", {"port": self.input_choice})
            return
        try:
            self._input = self._backend.open_input(wanted, self._deliver)
        except CodedError as error:
            self.input_error = error.info
            logger.error("No se pudo abrir la entrada MIDI: %s", error.info)
            return
        self.input_name = wanted
        self.input_error = ErrorInfo()

    def _reconcile_output(self, available: list[str]) -> None:
        if self._output is not None and self.output_name not in available:
            lost = port_identity(self.output_name)
            self._close_output()
            self.output_error = ErrorInfo("midi-output-lost", {"port": lost})
            logger.warning("Se perdió el puerto MIDI de salida %s", lost)
        wanted = self._wanted(self.output_choice, available, False)
        if self._output is not None and wanted == self.output_name:
            return
        if wanted is None:
            if self.output_choice not in (AUTO_PORT, NO_PORT) and not self.output_error:
                self.output_error = ErrorInfo("midi-output-missing", {"port": self.output_choice})
            return
        try:
            self._output = self._backend.open_output(wanted)
        except CodedError as error:
            self.output_error = error.info
            logger.error("No se pudo abrir la salida MIDI: %s", error.info)
            return
        self.output_name = wanted
        self.output_error = ErrorInfo()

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
        """Manda una nota a la salida abierta, por el canal pedido (0 a 15); sin salida no hace nada. Una falla de
        envío cierra la salida con error para que `refresh()` la reabra."""
        if self._output is None:
            return
        self._channels_sent.add(channel)
        try:
            self._output.send(note_message(event, channel))
        except (OSError, RuntimeError, SystemError) as error:
            lost = port_identity(self.output_name)
            self._close_output()
            self.output_error = ErrorInfo("midi-output-lost", {"port": lost}, str(error))
            logger.error("Falló el envío MIDI a %s: %s", lost, error)

    def silence_output(self) -> None:
        """Apaga todas las notas de la salida, en cada canal por el que se mandó algo (corte de pausa, salto o cierre)."""
        if self._output is None:
            return
        try:
            for channel in sorted(self._channels_sent):
                self._output.send(all_notes_off_message(channel))
        except (OSError, RuntimeError, SystemError) as error:
            logger.error("Falló el corte de notas MIDI: %s", error)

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
