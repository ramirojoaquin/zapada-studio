"""Mide el detector de golpes de batería (zapada.transcription.drum_hits) contra una referencia con golpes conocidos.

Arma 32 compases a 112 negras por minuto con bombo, caja (con notas fantasma), hi-hat cerrado y abierto, 3 toms,
ride y crash; los renderiza pieza por pieza con FluidSynth (canal 10, General MIDI) con cada banco de sonidos pedido,
mezcla en cada pista un eco de las otras piezas (-30, -24 y -18 dB, como deja DrumSep) y compara lo detectado con lo
escrito, con 30 ms de tolerancia:

- F1 de los golpes de todas las piezas;
- toms con la nota correcta entre los golpes de tom encontrados: 45, 47 y 50 si el banco tiene 3 toms distintos; un kit
  de 4 piezas usa el mismo tambor para 45 y 47, y ahí lo correcto es 45 y 50 (2 toms);
- hi-hat abierto (46) o cerrado (42) correcto entre los golpes de hi-hat encontrados.

Uso: PYTHONPATH=src .venv/bin/python scripts/measure-drum-hits.py <carpeta-temporal> [banco.sf2 ...]
Necesita `fluidsynth` en el PATH. No toca ningún dispositivo de sonido (renderiza a archivo).
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import mido
import numpy as np
import soundfile

from zapada.transcription import drum_hits

BEATS_PER_MINUTE = 112
BARS = 32
RATE = 44100
TOLERANCE_SECONDS = 0.03
BLEED_DB = (-30.0, -24.0, -18.0)
DEFAULT_BANKS = ("/usr/share/sounds/sf2/FluidR3_GM.sf2", "/usr/share/sounds/sf2/Black_Pearl_4_LV2.sf2",
                 "/usr/share/sounds/sf2/Red_Zeppelin_4_LV2.sf2")
STEM_NOTES = {"kick": (36,), "snare": (38,), "toms": (45, 47, 50), "hi_hat": (42, 46), "ride": (51,),
              "crash": (49,)}


def build_reference(seed: int = 7) -> list[tuple[float, int, int]]:
    """Los golpes (segundo, nota GM, intensidad) de la referencia: groove de rock con fills de tom cada 4 compases,
    hi-hat abierto en el "y" del 4 de los compases impares y ride en los compases 17 a 24."""
    random = np.random.default_rng(seed)
    sixteenth = 60.0 / BEATS_PER_MINUTE / 4
    hits: list[tuple[float, int, int]] = []

    def add(bar: int, step: int, note: int, velocity: int) -> None:
        jitter = int(random.integers(-12, 13))
        hits.append(((bar * 16 + step) * sixteenth, note, int(np.clip(velocity + jitter, 20, 127))))

    for bar in range(BARS):
        is_fill = bar % 4 == 3
        is_ride = 16 <= bar < 24
        if bar % 4 == 0:
            add(bar, 0, 49, 110)
        for step in (0, 8, 10) if bar % 2 else (0, 8):
            add(bar, step, 36, 105)
        for step in (4, 12):
            if not (is_fill and step == 12):
                add(bar, step, 38, 100)
        if bar % 2 == 0 and not is_fill:
            add(bar, 7, 38, 35)
        for step in range(0, 8 if is_fill else 16, 4 if is_ride else 2):
            if is_ride:
                add(bar, step, 51, 90)
            elif step == 14 and bar % 2 == 1:
                add(bar, step, 46, 95)
            else:
                add(bar, step, 42, 85)
        if is_fill:
            for step, note in zip(range(8, 16), (50, 50, 47, 47, 45, 45, 45, 45), strict=False):
                add(bar, step, note, 100)
    return sorted(hits)


def write_piece_midi(path: Path, hits: list[tuple[float, int, int]], notes: tuple[int, ...], channel: int) -> None:
    midi = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    midi.tracks.append(track)
    track.append(mido.MetaMessage("set_tempo", tempo=round(60_000_000 / BEATS_PER_MINUTE), time=0))
    ticks_per_second = 480 * BEATS_PER_MINUTE / 60
    events = []
    for seconds, note, velocity in hits:
        if note in notes:
            tick = round(seconds * ticks_per_second)
            events += [(tick, mido.Message("note_on", channel=channel, note=note, velocity=velocity)),
                       (tick + 60, mido.Message("note_off", channel=channel, note=note, velocity=0))]
    events.sort(key=lambda event: event[0])
    previous = 0
    for tick, message in events:
        track.append(message.copy(time=tick - previous))
        previous = tick
    track.append(mido.MetaMessage("end_of_track", time=480 * 8))
    midi.save(str(path))


def has_percussion_bank(bank: Path) -> bool:
    """Si el banco trae el kit en el banco 128 (General MIDI); los kits sueltos lo traen en el banco 0. Lee los
    encabezados de presets (`phdr`, 38 bytes cada uno) del SoundFont."""
    data = bank.read_bytes()
    start = data.find(b"phdr")
    size = int.from_bytes(data[start + 4:start + 8], "little")
    records = data[start + 8:start + 8 + size]
    return any(int.from_bytes(records[offset + 22:offset + 24], "little") == 128
               for offset in range(0, len(records) - 38, 38))


def render(bank: Path, midi: Path, output: Path) -> np.ndarray:
    subprocess.run(["fluidsynth", "-ni", "-q", "-g", "0.8", "-r", str(RATE), "-F", str(output), str(bank),
                    str(midi)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    samples, rate = soundfile.read(str(output), dtype="float32", always_2d=True)
    if rate != RATE:
        raise RuntimeError(f"{output}: {rate} Hz")
    return samples.mean(axis=1)


def match(found: list[tuple[float, int]], expected: list[tuple[float, int]]) -> list[tuple[int, int]]:
    """Pares (encontrado, esperado) por cercanía en el tiempo, cada uno usado una vez."""
    pairs, used = [], set()
    for found_index, (seconds, _) in enumerate(found):
        best, best_distance = None, TOLERANCE_SECONDS
        for expected_index, (expected_seconds, _) in enumerate(expected):
            distance = abs(seconds - expected_seconds)
            if expected_index not in used and distance <= best_distance:
                best, best_distance = expected_index, distance
        if best is not None:
            used.add(best)
            pairs.append((found_index, best))
    return pairs


def render_pieces(bank: Path, folder: Path, hits: list[tuple[float, int, int]]) -> dict[str, np.ndarray]:
    # Un kit suelto (banco 0) suena en un canal melódico; un banco General MIDI, en el canal 10 de percusión.
    channel = 9 if has_percussion_bank(bank) else 0
    clean = {}
    for stem, notes in STEM_NOTES.items():
        midi = folder / f"{bank.stem}-{stem}.mid"
        write_piece_midi(midi, hits, notes, channel)
        clean[stem] = render(bank, midi, folder / f"{bank.stem}-{stem}.wav")
    length = max(len(samples) for samples in clean.values())
    return {stem: np.pad(samples, (0, length - len(samples))) for stem, samples in clean.items()}


def expected_tom_notes(clean_toms: np.ndarray, hits: list[tuple[float, int, int]]) -> dict[int, int]:
    """La nota que el detector debería dar a cada tom escrito según los toms distintos del banco: un kit de 4 piezas
    usa el mismo tambor para 45 y 47, y ahí lo correcto son 2 toms (45 y 50)."""
    fundamentals = {note: float(np.median([drum_hits.tom_fundamental(clean_toms, RATE, seconds)
                                           for seconds, hit_note, _ in hits if hit_note == note]))
                    for note in sorted(STEM_NOTES["toms"])}
    drums: list[list[int]] = []
    for note in sorted(fundamentals, key=fundamentals.get):
        if drums and np.log2(fundamentals[note] / fundamentals[drums[-1][-1]]) <= drum_hits.TOM_GAP_OCTAVES:
            drums[-1].append(note)
        else:
            drums.append([note])
    notes = drum_hits.tom_notes(len(drums))
    return {note: notes[rank] for rank, drum in enumerate(drums) for note in drum}


def measure(bank: Path, folder: Path, hits: list[tuple[float, int, int]]) -> list[str]:
    clean = render_pieces(bank, folder, hits)
    tom_answer = expected_tom_notes(clean["toms"], hits)
    lines = []
    for bleed_db in BLEED_DB:
        gain = 10 ** (bleed_db / 20)
        stems = {stem: (clean[stem] + gain * sum(other for name, other in clean.items() if name != stem), RATE)
                 for stem in clean}
        results = drum_hits.detect_kit_hits(stems)
        true_positives = found_count = 0
        toms, hats = [0, 0], [0, 0]
        for stem, notes in STEM_NOTES.items():
            expected = [(seconds, note) for seconds, note, _ in hits if note in notes]
            found = [(hit.start, hit.gm_note) for hit in results[stem][0]]
            pairs = match(found, expected)
            true_positives += len(pairs)
            found_count += len(found)
            tally = toms if stem == "toms" else hats if stem == "hi_hat" else None
            if tally is not None:
                for found_index, expected_index in pairs:
                    wanted = expected[expected_index][1]
                    tally[0] += found[found_index][1] == (tom_answer[wanted] if stem == "toms" else wanted)
                    tally[1] += 1
        precision = true_positives / max(1, found_count)
        recall = true_positives / max(1, len(hits))
        f1 = 2 * precision * recall / max(1e-9, precision + recall)
        lines.append(f"{bank.stem:24s} {bleed_db:+5.0f} dB  F1 {f1:.3f}  toms {toms[0]}/{toms[1]} "
                     f"({len(set(tom_answer.values()))} distintos)  "
                     f"hi-hat abierto o cerrado {hats[0]}/{hats[1]}")
    return lines


def main(arguments: list[str]) -> int:
    if not arguments:
        print(__doc__, file=sys.stderr)
        return 2
    folder = Path(arguments[0])
    folder.mkdir(parents=True, exist_ok=True)
    banks = [Path(path) for path in (arguments[1:] or DEFAULT_BANKS)]
    hits = build_reference()
    counts = {note: sum(1 for _, hit_note, _ in hits if hit_note == note) for note in sorted({hit[1] for hit in hits})}
    print(f"Referencia: {len(hits)} golpes, por nota GM {counts}")
    for bank in banks:
        for line in measure(bank, folder, hits):
            print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
