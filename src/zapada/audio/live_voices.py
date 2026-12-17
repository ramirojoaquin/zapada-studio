"""Live sound of every instrument: one streaming sfizz synthesizer per track that plays its MIDI live, summed in one
output with the gain, pan, mute and solo of the track's lane. Without Qt; the process that runs it is
zapada.audio.live_voices_host and the app wraps it in zapada.app.player.live_voices.

Which tracks sound live and which are rendered is decided here (`plan_midi_playback`) from a table of the CPU each sound
costs, measured with libsfizz streaming (quality 2, 128 voices, 60 s of dense notes, 256-frame blocks: one block has
5.33 ms to be ready). A sound that does not fit in `LIVE_LIMIT_PERCENT` of one core together with the others, or that
cannot play live, is rendered as before."""
from __future__ import annotations

import math
from collections import deque
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from enum import Enum

import numpy as np

from zapada.audio.audio_output import SAMPLE_RATE
from zapada.audio.instrument_sounds import (
    NAKED_DRUMS,
    PIANO_SAMPLED_SOUND,
    InstrumentSound,
    ResolvedSound,
    sampled_note,
)
from zapada.audio.live_piano import (
    BLOCK_FRAMES,
    HIGHEST_MIDI_NOTE,
    LOWEST_MIDI_NOTE,
    LivePianoEngine,
    LiveSynth,
    PianoEvents,
    build_piano_events,
)
from zapada.transcription.glides import bend_points
from zapada.transcription.notes_io import bend_value

# What the live voices may use together, as a percentage of one core: the audio thread of their process must keep a wide
# margin (each block has 5.33 ms) while the mixer, mpv and the interface run on the same machine.
LIVE_LIMIT_PERCENT = 60.0
# CPU of a sound not in the table (orchestral strings, winds, brass, saxes, harmonicas, recorders, harpsichord and
# xylophone measured between 1.2 % and 3.9 %).
DEFAULT_VOICE_COST_PERCENT = 4.0
# (part of the SFZ path, percentage of one core), measured.
VOICE_COST_PERCENT: tuple[tuple[str, float], ...] = (
    ("Concert Harp", 14.1),
    ("Vibraphone", 12.9),
    (PIANO_SAMPLED_SOUND, 11.2),
    ("Glockenspiel", 9.4),
    ("Marimba", 8.1),
    (NAKED_DRUMS, 4.8),
    ("black-and-blue-basses", 2.4),
    ("shinyguitar", 1.9),
)
# Always rendered: the synthesizer takes 26 s to load and 10.9 % of a core, and the timpani goes over the block's
# budget (worst block 8.6 ms of 5.3).
ALWAYS_RENDERED_SOUNDS: tuple[str, ...] = ("caveman-cosmonaut", "Timpani.sfz")
# The level of a voice whose render level could not be measured: sfizz leaves each instrument well below the maximum,
# and this gain brings it to about the level of its levelled render (as the live piano does).
UNMEASURED_VOICE_GAIN = 2.5
# The frequency of A4 of the standard tuning: the fine tuning moves it.
STANDARD_A4_HZ = 440.0
# sfizz options of a live voice when its sound does not set its own: the costs above were measured with them (the
# piano's 256 voices and quality 3 take about twice the CPU on the harp, the marimba and the vibraphone).
LIVE_VOICE_POLYPHONY = 64
LIVE_VOICE_RESAMPLING_QUALITY = 2


class PlaybackPath(Enum):
    LIVE = "live"
    RENDER = "render"


@dataclass(frozen=True)
class PlanTrack:
    """A track that plays its MIDI: the SFZ of its sound ("" if it has none, so it can only be rendered) and whether
    nothing in its lane (an equalizer) needs the mixer's processing."""

    track: str
    sampled: str
    is_plain: bool = True
    is_derived: bool = False  # its notes are inside another track's (a drum piece): planned after the others


def voice_cost_percent(sampled: str) -> float:
    """Percentage of one core that the sound of this SFZ takes live."""
    return next((cost for part, cost in VOICE_COST_PERCENT if part in sampled), DEFAULT_VOICE_COST_PERCENT)


def is_always_rendered(sampled: str) -> bool:
    return any(part in sampled for part in ALWAYS_RENDERED_SOUNDS)


def plan_midi_playback(tracks: Sequence[PlanTrack], is_live_available: bool,
                       current_live: Collection[str] = (), limit_percent: float = LIVE_LIMIT_PERCENT,
                       wanted: Collection[str] | None = None) -> dict[str, PlaybackPath]:
    """How each track plays its MIDI. Live while the host can play it (`is_live_available`), the sound is sampled and
    allowed, the lane needs no equalizer, and the sum of costs stays within `limit_percent`. `wanted` are the tracks
    that play their MIDI now (None: all of them); the others are planned to load their voice ahead. In order: the
    wanted ones that already sound live keep their place (a change never takes the sound from a track that is
    playing), then the other wanted ones, then the rest; within each, the tracks derived from the drums last (their
    whole MIDI plays while they keep their default), the ones already live first and then the cheapest. The rest are
    rendered."""
    plan = {track.track: PlaybackPath.RENDER for track in tracks}
    if not is_live_available:
        return plan
    candidates = [track for track in tracks if track.sampled and track.is_plain
                  and not is_always_rendered(track.sampled)]
    wanted = {track.track for track in tracks} if wanted is None else set(wanted)
    candidates.sort(key=lambda track: (not (track.track in wanted and track.track in current_live),
                                       track.track not in wanted, track.is_derived, track.track not in current_live,
                                       voice_cost_percent(track.sampled), track.track))
    used = 0.0
    for track in candidates:
        cost = voice_cost_percent(track.sampled)
        if used + cost <= limit_percent:
            used += cost
            plan[track.track] = PlaybackPath.LIVE
    return plan


@dataclass(frozen=True)
class VoiceNotes:
    """The notes of a part as the file has them: seconds, MIDI pitch and velocity, the sustain pedal spans and the
    pitch bend of its glides (times and pitch wheel values, as the part's MIDI carries them)."""

    starts: np.ndarray
    ends: np.ndarray
    pitches: np.ndarray
    velocities: np.ndarray
    pedal: tuple[dict, ...] = ()
    bend_times: np.ndarray = field(default_factory=lambda: np.zeros(0))
    bend_values: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))

    def is_same(self, other: VoiceNotes) -> bool:
        """The same notes, pedal and bends (read again from the same file)."""
        return (self.pedal == other.pedal and np.array_equal(self.starts, other.starts)
                and np.array_equal(self.ends, other.ends) and np.array_equal(self.pitches, other.pitches)
                and np.array_equal(self.velocities, other.velocities)
                and np.array_equal(self.bend_times, other.bend_times)
                and np.array_equal(self.bend_values, other.bend_values))


def read_voice_notes(notes: list[dict], pedal: list[dict]) -> VoiceNotes:
    bends = bend_points(notes)
    return VoiceNotes(np.array([note["start"] for note in notes], dtype=np.float64),
                      np.array([note["end"] for note in notes], dtype=np.float64),
                      np.array([note["pitch"] for note in notes], dtype=np.int16),
                      np.array([note.get("velocity", 0) for note in notes], dtype=np.int16), tuple(pedal),
                      np.array([time for time, _ in bends], dtype=np.float64),
                      np.array([bend_value(semitones) for _, semitones in bends], dtype=np.int16))


def voice_pitches(sound: InstrumentSound, pitches: np.ndarray, transpose: int) -> np.ndarray:
    """The SFZ note of each pitch, as the render sends it: a percussion keeps its notes (a transposition does not move
    the drums; each note goes to the piece of its kit that plays it), the rest are moved by the app's transposition
    and then fitted to the SFZ's range."""
    if sound.is_percussion:
        return np.array([sampled_note(sound, int(pitch)) for pitch in pitches], dtype=np.int16)
    return np.array([sampled_note(sound, int(pitch) + transpose) for pitch in pitches], dtype=np.int16)


def build_voice_events(notes: VoiceNotes, sound: InstrumentSound, transpose: int) -> PianoEvents:
    """Events of a part for its synthesizer, with the notes already fitted (the engine's transposition stays at 0)."""
    in_range = np.ones(len(notes.pitches), dtype=bool)
    pitches = voice_pitches(sound, notes.pitches, transpose)
    in_range &= (pitches >= LOWEST_MIDI_NOTE) & (pitches <= HIGHEST_MIDI_NOTE)
    pedal = [] if sound.is_percussion else list(notes.pedal)
    bends = None if sound.is_percussion else (notes.bend_times, notes.bend_values)
    return build_piano_events(notes.starts[in_range], notes.ends[in_range], pitches[in_range],
                              notes.velocities[in_range], pedal, bends)


def tuning_frequency(fine_semitones: float) -> float:
    """The A4 an SFZ must play with so its notes sound `fine_semitones` higher (or lower), as the fine tuning moves the
    recorded audio."""
    return STANDARD_A4_HZ * 2.0 ** (fine_semitones / 12.0)


@dataclass(frozen=True)
class VoiceSpec:
    """What the host needs to start a voice: the resolved sound (its SFZ and sfizz options) and the track's audio
    ("" if it has none), whose level the voice is matched to like its render is."""

    sound: ResolvedSound
    reference_audio: str = ""


def pan_gains(pan: float) -> tuple[float, float]:
    """(left, right) of a stereo voice with pan from -1 to 1: the balance the mixer gives its stereo tracks (the
    opposite side goes down with the cosine, the same side stays at 1)."""
    pan = max(-1.0, min(1.0, pan))
    reduction = math.cos(abs(pan) * math.pi / 2.0)
    return (1.0, reduction) if pan < 0.0 else (reduction, 1.0)


class VoiceCommand(Enum):
    """What the host posts to the audio thread of the voices (see `LiveVoicesEngine.commands`)."""

    ADD = "add"
    REMOVE = "remove"
    PAN = "pan"


class LiveVoice:
    """A track's synthesizer and its scheduler; the engine's gain ramp is the voice's volume."""

    def __init__(self, synth: LiveSynth, clock, sample_rate: int, max_block_frames: int) -> None:
        self.engine = LivePianoEngine(synth, clock, sample_rate, max_block_frames)
        self.synth = synth
        self.buffer = np.zeros((max_block_frames, 2), dtype=np.float32)
        self.left, self.right = 1.0, 1.0
        # Not rendered while its gain is 0 (a loaded voice whose track plays its recording, is muted or out of the
        # solo): it costs no CPU until it is heard again.
        self.is_resting = False


class LiveVoicesEngine:
    """Renders every voice at the playback clock's position and adds them up; a voice whose gain is 0 is not rendered,
    so loaded voices of tracks that play their recording cost no CPU. The interface-side orders are left in a queue and
    applied at the start of the next block, like the piano's."""

    def __init__(self, clock, sample_rate: int = SAMPLE_RATE, max_block_frames: int = BLOCK_FRAMES) -> None:
        self.clock = clock
        self.sample_rate = sample_rate
        self.max_block_frames = max_block_frames
        self.commands: deque = deque()
        self._voices: dict[str, LiveVoice] = {}
        self._loop: tuple[float, float] | None = None

    def create_voice(self, synth: LiveSynth) -> LiveVoice:
        return LiveVoice(synth, self.clock, self.sample_rate, self.max_block_frames)

    def post_add(self, voice_id: str, voice: LiveVoice) -> None:
        self.commands.append((VoiceCommand.ADD, voice_id, voice))

    def post_remove(self, voice_id: str) -> None:
        self.commands.append((VoiceCommand.REMOVE, voice_id, None))

    def post_pan(self, voice_id: str, pan: float) -> None:
        self.commands.append((VoiceCommand.PAN, voice_id, pan_gains(pan)))

    def _apply_commands(self) -> None:
        while self.commands:
            name, voice_id, value = self.commands.popleft()
            if name is VoiceCommand.ADD:
                self._voices[voice_id] = value
            elif name is VoiceCommand.REMOVE:
                self._voices.pop(voice_id, None)
            elif voice_id in self._voices:
                self._voices[voice_id].left, self._voices[voice_id].right = value

    def render(self, output: np.ndarray, heard_at: float) -> None:
        """Fills `output` (frames x 2, float32) with the sum of the voices heard starting at the monotonic instant
        `heard_at`."""
        frames = len(output)
        done = 0
        while done < frames:
            count = min(self.max_block_frames, frames - done)
            self._render_block(output[done:done + count], heard_at + done / self.sample_rate)
            done += count

    def _render_block(self, output: np.ndarray, heard_at: float) -> None:
        self._apply_commands()
        output.fill(0.0)
        for voice in self._voices.values():
            if voice.engine.is_silent():
                voice.is_resting = True
                continue
            if voice.is_resting:
                voice.engine.resume()
                voice.is_resting = False
            block = voice.buffer[:len(output)]
            voice.engine.render(block, heard_at)
            output[:, 0] += block[:, 0] * voice.left
            output[:, 1] += block[:, 1] * voice.right
        np.clip(output, -1.0, 1.0, out=output)

