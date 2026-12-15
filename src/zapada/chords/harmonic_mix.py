"""The harmonic mix of a separated work: the tracks that carry the chords, without drums, percussion or vocals, at the
sample rate and level of the original mix.

Which tracks come from the curation and the taxonomy (`zapada.separation`), not from file names: a separated track
counts only if the curation kept it (or the user recovered it) and none of the heads it covers belongs to the
percussion or voice family; the heads of "other" that are percussion or voice are subtracted from it, as the mixer
does with the components of a track.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile

from zapada.separation.curation import SEPARATED_COVERS, TAXONOMY
from zapada.separation.stem_curation import is_stem_kept, read_curation_document_or_none, stem_curation_from_payload
from zapada.separation.stems import OTHERS_STEM, STEMS_FROM_MIX, read_manifest_or_none
from zapada.works.work import WorkPaths

# Families of the taxonomy that do not carry the chords.
NON_HARMONIC_FAMILIES = frozenset({"percussion", "voice"})


@dataclass(frozen=True)
class HarmonicSource:
    """A file of the harmonic mix and the gain it enters with (1 adds it, -1 takes it out)."""

    file: Path
    gain: float = 1.0


def is_harmonic_head(head: str) -> bool:
    """A head of the taxonomy that carries chords: not percussion and not a voice. An unknown head is harmonic."""
    entry = TAXONOMY.get(head)
    return entry is None or entry.family not in NON_HARMONIC_FAMILIES


def is_harmonic_stem(stem: str) -> bool:
    """A separated track whose heads are not percussion or voice (the track without a family, "other", is a mix of
    instruments)."""
    return all(is_harmonic_head(head) for head in SEPARATED_COVERS.get(stem, ()))


def select_harmonic_sources(paths: WorkPaths) -> list[HarmonicSource]:
    """The files that make the harmonic mix of a work, from its curation: the kept harmonic tracks and, taken out of
    "other", the percussion and voice heads that were saved. Empty if there is no separated track to use."""
    manifest = read_manifest_or_none(paths.stems_manifest_file)
    payload = read_curation_document_or_none(paths.curation_file)
    curation = None if payload is None else stem_curation_from_payload(payload)
    sources = [HarmonicSource(paths.stem_file(stem)) for stem in STEMS_FROM_MIX
               if is_harmonic_stem(stem) and is_stem_kept(manifest, curation, stem) and paths.stem_file(stem).is_file()]
    if payload is not None and any(source.file == paths.stem_file(OTHERS_STEM) for source in sources):
        sources += [HarmonicSource(paths.stems_dir / str(head["file"]), -1.0) for head in payload.get("heads", [])
                    if head.get("stem") == OTHERS_STEM and not is_harmonic_head(str(head["head"]))]
    return sources


def read_stem_samples(stem_file: Path, sample_rate: int) -> np.ndarray | None:
    """A track as mono samples at `sample_rate`; None if the file is missing or cannot be read."""
    if not stem_file.is_file():
        return None
    try:
        samples, stem_rate = soundfile.read(str(stem_file), dtype="float32", always_2d=True)
    except (OSError, soundfile.LibsndfileError):
        return None
    mono = samples.mean(axis=1)
    if stem_rate == sample_rate:
        return mono
    from scipy.signal import resample_poly

    divisor = int(np.gcd(stem_rate, sample_rate))
    return resample_poly(mono, sample_rate // divisor, stem_rate // divisor).astype(np.float32)


def build_harmonic_mix(sources: Sequence[HarmonicSource], sample_rate: int, length: int) -> np.ndarray | None:
    """The signed sum of the readable files, trimmed or padded with silence to `length` samples (that of the mix, so
    the chords keep the mix's time). None if no file with a positive gain can be read: the caller falls back to the
    whole mix."""
    mix = np.zeros(length, dtype=np.float32)
    has_stems = False
    for source in sources:
        samples = read_stem_samples(source.file, sample_rate)
        if samples is None:
            continue
        has_stems = has_stems or source.gain > 0
        count = min(length, len(samples))
        mix[:count] += source.gain * samples[:count]
    return mix if has_stems else None
