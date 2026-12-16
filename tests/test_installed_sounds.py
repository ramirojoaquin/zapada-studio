"""The installed SFZ sound as the sounds table says: for each profile with a chosen SFZ, notes are rendered along its
range through the same path as the app (the part's MIDI, prepared SFZ, sfizz) and it is checked that no sample
is missing, that each note has audio and that the pitch is the note's (within 50 cents). It is skipped if the
sound library or sfizz are not on this machine. Nothing goes to an audio device: sfizz writes a WAV."""
import re
import subprocess
from pathlib import Path

import librosa
import mido
import numpy
import pytest
import soundfile

from zapada.audio import instrument_sounds, part_audio
from zapada.audio.instrument_sounds import (
    FAMILY_SOUNDS,
    INSTRUMENT_SOUNDS,
    PERCUSSION,
    InstrumentSound,
    ResolvedSound,
    sampled_note,
)
from zapada.audio.soundfont import find_sfizz_render
from zapada.instruments import percussion, percussion_sounds
from zapada.instruments.catalog import load_catalog

RATE = 44100
NOTE_SECONDS = 1.2
NOTE_SPACING = 2.0
NOTE_STEP = 3
MINIMUM_RMS = 1e-4
# The pitch is measured on the body of the note: high percussive sounds (xylophone) are already noise after half a
# second.
PITCH_START, PITCH_END = 0.12, 0.6
PEAK_START, PEAK_END = 0.1, 1.0
MAXIMUM_CENTS = 50
SEARCH_SEMITONES = 7
PIANO = INSTRUMENT_SOUNDS["piano"]

pytestmark = pytest.mark.skipif(find_sfizz_render() is None or not instrument_sounds.sounds_dir().is_dir(),
                                reason="no sfizz_render or sound library")


def sampled_sounds() -> dict[InstrumentSound, list[str]]:
    """Each sound with a chosen SFZ (except the piano, which does not change) and the profiles and families that use
    it."""
    users: dict[InstrumentSound, list[str]] = {}
    for name, sound in (*INSTRUMENT_SOUNDS.items(),
                        *((f"family {key}", value) for key, value in FAMILY_SOUNDS.items())):
        if sound.sampled and sound != PIANO:
            users.setdefault(sound, []).append(name)
    return users


def catalog_range(sound: InstrumentSound, names: list[str]) -> tuple[int, int]:
    catalog = load_catalog()
    ranges = [(item.range_low, item.range_high) for name in names for item in catalog.instruments
              if item.id == name and item.range_low is not None]
    if not ranges:
        return sound.sampled_range or (36, 84)
    return min(low for low, _ in ranges), max(high for _, high in ranges)


def pitches_to_check(low: int, high: int) -> list[int]:
    return sorted({*range(low, high + 1, NOTE_STEP), low, high})


def render_notes(sound: InstrumentSound, pitches: list[int], tmp_path: Path) -> tuple[numpy.ndarray, str]:
    resolved = instrument_sounds.resolve_sound_for(sound)
    assert resolved.sfz is not None, f"{sound.sampled} is not installed"
    notes = [{"pitch": pitch, "start": 0.3 + index * NOTE_SPACING, "end": 0.3 + index * NOTE_SPACING + NOTE_SECONDS,
              "velocity": 90} for index, pitch in enumerate(pitches)]
    midi_path, wav_path = tmp_path / "notes.mid", tmp_path / "notes.wav"
    part_audio.build_part_midi(notes, [], resolved).save(str(midi_path))
    command = part_audio.build_part_command(resolved, midi_path, wav_path, RATE, tmp_path)
    assert "--wav" in command and not any("jack" in word.lower() or "alsa" in word.lower() for word in command)
    completed = subprocess.run(command, capture_output=True, text=True, check=False)
    assert completed.returncode == 0, completed.stderr[-300:]
    samples, rate = soundfile.read(wav_path, dtype="float32", always_2d=True)
    assert rate == RATE
    return samples.mean(axis=1), completed.stdout + completed.stderr


def window(samples: numpy.ndarray, index: int, start: float = 0.0, end: float = NOTE_SECONDS) -> numpy.ndarray:
    """The audio of note `index` between `start` and `end` seconds after its attack."""
    begin = 0.3 + index * NOTE_SPACING
    return samples[int((begin + start) * RATE):int((begin + end) * RATE)]


def cents_off(samples: numpy.ndarray, index: int, expected: int) -> float:
    segment = window(samples, index, PITCH_START, PITCH_END)
    fmin = max(float(librosa.midi_to_hz(expected - SEARCH_SEMITONES)), 25.0)
    fmax = min(float(librosa.midi_to_hz(expected + SEARCH_SEMITONES)), RATE / 2.5)
    frame_length = int(2 ** numpy.ceil(numpy.log2(RATE / fmin * 2.5)))
    hertz = float(numpy.median(librosa.yin(segment, fmin=fmin, fmax=fmax, sr=RATE, frame_length=frame_length)))
    yin_cents = 100 * (69 + 12 * float(numpy.log2(hertz / 440)) - expected)
    return min(yin_cents, peak_cents(window(samples, index, PEAK_START, PEAK_END), expected), key=abs)


def peak_cents(segment: numpy.ndarray, expected: int) -> float:
    """Cents between the strongest spectrum peak, within 2 semitones of the note, and the note. It complements
    yin, which in the low notes of a wind or in a short attack is off by a few tens of cents."""
    size = 1 << 18
    spectrum = numpy.abs(numpy.fft.rfft(segment * numpy.hanning(len(segment)), n=size))
    frequencies = numpy.fft.rfftfreq(size, 1 / RATE)
    target = float(librosa.midi_to_hz(expected))
    near = (frequencies > target * 2 ** (-2 / 12)) & (frequencies < target * 2 ** (2 / 12))
    return 1200 * float(numpy.log2(frequencies[near][numpy.argmax(spectrum[near])] / target))


SOUND_USERS = sampled_sounds()
PITCHED = {sound: names for sound, names in SOUND_USERS.items() if not sound.is_percussion}


@pytest.mark.parametrize("sound", list(PITCHED), ids=lambda sound: "+".join(PITCHED[sound]))
def test_pitched_sound_plays_every_note_in_tune(sound: InstrumentSound, tmp_path: Path) -> None:
    low, high = catalog_range(sound, PITCHED[sound])
    pitches = pitches_to_check(low, high)
    samples, output = render_notes(sound, pitches, tmp_path)
    problems = [line for line in output.splitlines()
                if any(word in line.lower() for word in ("missing", "cannot", "error"))]
    assert not problems, problems[:3]
    mute, out_of_tune = [], []
    for index, pitch in enumerate(pitches):
        if float(numpy.sqrt(numpy.mean(window(samples, index) ** 2))) < MINIMUM_RMS:
            mute.append(pitch)
            continue
        expected = sampled_note(sound, pitch) - sound.note_offset
        cents = cents_off(samples, index, expected)
        if abs(cents) > MAXIMUM_CENTS:
            out_of_tune.append((pitch, round(cents)))
    assert not mute, f"silent notes: {mute}"
    assert not out_of_tune, f"out of tune notes (note, cents): {out_of_tune}"


@pytest.mark.parametrize("sound", list(PITCHED), ids=lambda sound: "+".join(PITCHED[sound]))
def test_pitched_sound_grows_with_velocity(sound: InstrumentSound, tmp_path: Path) -> None:
    """The dynamics come from the velocity, without controllers: a loud note never sounds lower than a soft one."""
    low, high = catalog_range(sound, PITCHED[sound])
    middle = (low + high) // 2
    resolved = instrument_sounds.resolve_sound_for(sound)
    levels = []
    for velocity in (30, 120):
        notes = [{"pitch": middle, "start": 0.3, "end": 1.5, "velocity": velocity}]
        midi_path, wav_path = tmp_path / f"v{velocity}.mid", tmp_path / f"v{velocity}.wav"
        part_audio.build_part_midi(notes, [], resolved).save(str(midi_path))
        subprocess.run(part_audio.build_part_command(resolved, midi_path, wav_path, RATE, tmp_path / str(velocity)),
                       capture_output=True, check=True)
        samples, _ = soundfile.read(wav_path, dtype="float32", always_2d=True)
        levels.append(float(numpy.sqrt(numpy.mean(samples ** 2))))
    assert levels[1] >= levels[0], levels


KITS = {sound: names for sound, names in SOUND_USERS.items() if sound.kit is not None}
# The sample that tells each articulation or drum of a lane apart, in the kit of the drums and the percussion.
STROKE_SAMPLES = {62: "Conga_HitFM", 63: "Conga_HitN", 64: "Tumba_HitN", 60: "BongoH_Hit1", 61: "BongoL_Hit1",
                  65: "Snare2_HitNS", 66: "Snare3M_HitNS", 67: "Agogo_High", 68: "Agogo_Low", 73: "Guiro_Hit",
                  74: "Guiro_Med", 80: "Triangle1_HitFM", 81: "Triangle1_Hit_", 88: "Cajon_hit2", 89: "HDrumL_Hit_"}


@pytest.mark.parametrize("sound", list(KITS), ids=lambda sound: "+".join(KITS[sound]))
def test_every_note_of_a_percussion_kit_sounds(sound: InstrumentSound, tmp_path: Path) -> None:
    """Each piece of the kit and each lane note (the drum pieces, the percussion of docs/formats.md and the unnamed
    lanes) sound, through the same MIDI, staged SFZ and sfizz as the app, with no sample missing."""
    resolved = instrument_sounds.resolve_sound_for(sound)
    assert resolved.sfz is not None, f"{sound.sampled} is not installed"
    pitches = sorted({*sound.kit.notes, *(piece.gm_note for piece in percussion.load_pieces()),
                      *(item.gm_note for item in percussion_sounds.load_sounds()),
                      *range(percussion_sounds.UNKNOWN_FIRST_NOTE, 113)})
    notes = [{"pitch": pitch, "start": 0.3 + index * NOTE_SPACING, "end": 0.4 + index * NOTE_SPACING, "velocity": 100}
             for index, pitch in enumerate(pitches)]
    midi_path, wav_path = tmp_path / "drums.mid", tmp_path / "drums.wav"
    part_audio.build_part_midi(notes, [], resolved).save(str(midi_path))
    assert {message.channel for message in mido.MidiFile(str(midi_path)).tracks[1] if message.type == "note_on"} == {9}
    completed = subprocess.run(part_audio.build_part_command(resolved, midi_path, wav_path, RATE, tmp_path),
                               capture_output=True, text=True, check=False)
    assert completed.returncode == 0 and "missing" not in (completed.stdout + completed.stderr).lower()
    samples, _ = soundfile.read(wav_path, dtype="float32", always_2d=True)
    silent = []
    for index, pitch in enumerate(pitches):
        start = int((0.3 + index * NOTE_SPACING) * RATE)
        if float(numpy.sqrt(numpy.mean(samples[start:start + int(1.0 * RATE)] ** 2))) < MINIMUM_RMS:
            silent.append(pitch)
    assert not silent, f"silent notes: {silent}"


def test_each_articulation_and_drum_of_the_percussion_plays_its_own_samples(tmp_path: Path) -> None:
    resolved = instrument_sounds.resolve_sound_for(PERCUSSION)
    text = instrument_sounds.stage_sfz(resolved, tmp_path).read_text(encoding="utf-8")
    for note, sample in STROKE_SAMPLES.items():
        regions = [region for region in text.split("<region>") if f"lokey={note}\n" in region]
        assert regions and all(sample in region for region in regions), note


def test_no_key_naked_drums_keeps_is_a_note_of_another_piece() -> None:
    """The keys of Naked Drums that stay where they are never collide with a VCSL stroke of the kit."""
    keymap = instrument_sounds.resolve_sound_for(PERCUSSION).sfz.with_name("Naked Drums GM keymap.txt")
    defines = dict(re.findall(r"#define (\$\w+) (\d+)", keymap.read_text(encoding="utf-8")))
    flat_notes = {note for note, _ in PERCUSSION.kit.flat_pieces()}
    kept = {name: int(key) for name, key in defines.items() if name not in instrument_sounds.NAKED_DRUMS_MOVED_KEYS}
    assert not {name for name, key in kept.items() if key in flat_notes}
    assert {note for note, piece in PERCUSSION.kit.pieces if piece.is_base} <= set(kept.values())


def test_resolved_sound_is_reported_when_installed() -> None:
    resolved = instrument_sounds.resolve_sound_for(INSTRUMENT_SOUNDS["violin"])
    assert isinstance(resolved, ResolvedSound) and resolved.is_sampled
