"""Percussion hits: every sound of a percussion track in its own lane, named when the classifier knows it. A few
seconds per song on the CPU (numpy and librosa).

1. Onsets: peaks of the spectral flux of the track (librosa), with a low threshold so that soft sounds under loud ones
   are not lost; those 40 dB below the strong ones are noise, and so is an onset whose peak is under a floor: the
   absolute one of the drum hits (-60 dBFS) or, for a track split from the drums, one relative to the whole drums
   (`drum_hits.parent_floor`). Without it a nearly empty track, measured only against itself, gives hundreds of
   hits from its echo.
2. What sounds at each onset: the sound classifier (`percussion_classifier`) hears its patch of the mel spectrum and
   says which classes start there (several at once: a conga under a cowbell), whether any percussion starts there
   (pitched leakage of a separated track does not) and an embedding of the sound.
3. Named lanes: each class at or above its threshold puts a hit in its lane (conga open, cowbell, shaker...). Lanes
   with several drums (congas, bongos, timbales, toms, agogo, wood block) split their hits by pitch.
4. Unnamed lanes: the percussion onsets with no class are grouped by their embeddings (average-linkage clustering)
   into "Percussion 1, 2..." lanes, never dropped: at most 12, and a group of fewer than 3 hits joins the most alike
   lane.
5. Intensity: each hit's strength against the strong hits of its lane, like the drum hits.

Measured on clips of held-out sound sources and on real recordings (docs/app.md, "Percussion transcription").
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import librosa
import numpy as np
from scipy.cluster import hierarchy

from zapada.audio.sound_network import SoundClassifier, SoundJudgement
from zapada.instruments import percussion_sounds
from zapada.transcription import drum_hits

SAMPLE_RATE = 44100
HOP_LENGTH = 256
FFT_SIZE = 2048
MEL_BANDS = 96
MEL_LOW_HZ = 30.0
MEL_HIGH_HZ = 16000.0
# Onsets: local maximum within ±5 frames (29 ms), local mean of ±17 frames (99 ms), at least 6 frames (35 ms) apart;
# threshold over the flux normalized by its 99th percentile, low so that a shaker under a conga is still an onset.
ONSET_PEAK_FRAMES = 5
ONSET_AVERAGE_FRAMES = 17
ONSET_WAIT_FRAMES = 6
ONSET_DELTA = 0.03
# What starts: the flux from 1 frame before to 2 after the onset (the strength of the onset).
ATTACK_FRAMES = (-1, 3)
# The classifier's patch: 8 frames (46 ms) before the onset to 56 after (325 ms); what is new is measured against its
# first 4 frames.
PATCH_BEFORE = 8
PATCH_FRAMES = 64
PRIOR_FRAMES = 4
# Onsets below this share of the track's strong onsets (90th percentile), in dB, are noise.
ONSET_GATE_DB = 40.0
REFERENCE_PERCENTILE = 90
# An onset is percussion (and so gets a lane even unnamed) when the classifier's presence reaches this.
PRESENCE_THRESHOLD = 0.5
# Percussion onsets: grouped by sound while the mean cosine distance of their embeddings stays under this; at most
# this many are clustered (the strongest), the rest join the nearest group.
GROUP_DISTANCE = 0.3
MAX_CLUSTERED_ONSETS = 3000
# A group of onsets takes a class when it is, on average, at least this likely, and the most likely one of
# this share of its onsets. These 3 rules were swept on clips of held-out sound sources kept apart from the measured
# ones (scripts/evaluate-percussion.py, docs/app.md "Percussion transcription"): best F-measure with fewest lanes.
LANE_CLASS_PROBABILITY = 0.25
LANE_CLASS_AGREEMENT = 0.6
# An onset in a named group keeps another class of its own (a second sound at the same time) from this probability.
SECOND_SOUND_PROBABILITY = 0.9
# A group's class names it when its onsets are on average this sure of it; otherwise its family does when they are this
# sure of the family (percussion_sounds.toml, [[family]]).
FINE_SURE = 0.9
FAMILY_PROBABILITY = 0.5
# A lane of a class joins its family's lane when they sound this alike (cosine distance of their centers).
FAMILY_JOIN_DISTANCE = 0.4
# A lane with fewer than this share of the percussion onsets joins an alike one unless its name is this sure.
SMALL_LANE_SHARE = 0.03
CONFIDENT_PROBABILITY = 0.8
# The classifier hears this many onsets at a time (the progress counts them).
JUDGED_BLOCK = 256
# An unnamed lane needs at least 3 hits: a smaller group joins the most alike lane.
MIN_LANE_HITS = 3
# Two hits of the same lane closer than this are one (two classes of a lane at the same onset).
SAME_HIT_SECONDS = 0.035
# Intensity like the drum hits: the reference hit is worth 100 and each dB less subtracts 99/30.
REFERENCE_VELOCITY = 100
VELOCITY_RANGE_DB = 30.0
MAX_VELOCITY = 127
HIT_SECONDS = 0.1
# Drums told apart by pitch: the fundamental in the first 80 ms, like the toms of the kit.
DRUM_LOW_HZ = 50.0
DRUM_HIGH_HZ = 1200.0


@dataclass(frozen=True)
class PercussionHit:
    """A hit: onset in seconds, MIDI note (its sound, so its lane), velocity and how sure the classifier is of its name
    (the probability of its class or family at the onset; 0 for an unnamed lane)."""

    start: float
    note: int
    velocity: int
    confidence: float = 0.0


def mel_power(samples: np.ndarray) -> np.ndarray:
    return librosa.feature.melspectrogram(y=samples, sr=SAMPLE_RATE, n_fft=FFT_SIZE, hop_length=HOP_LENGTH,
                                          n_mels=MEL_BANDS, fmin=MEL_LOW_HZ, fmax=MEL_HIGH_HZ, power=2.0)


def positive_flux(mel: np.ndarray) -> np.ndarray:
    """How much each band grows from a frame to the next (in magnitude, never negative)."""
    magnitude = np.sqrt(mel)
    return np.maximum(0.0, np.diff(magnitude, axis=1, prepend=magnitude[:, :1]))


def detect_onsets(mel: np.ndarray) -> np.ndarray:
    """Onset frames: peaks of the flux of the mel spectrum in dB, normalized by its 99th percentile."""
    envelope = librosa.onset.onset_strength(S=librosa.power_to_db(mel), sr=SAMPLE_RATE, lag=1, max_size=3)
    scale = float(np.percentile(envelope, 99)) if envelope.size else 0.0
    if scale <= 0:
        return np.zeros(0, dtype=int)
    return librosa.util.peak_pick(envelope / scale, pre_max=ONSET_PEAK_FRAMES, post_max=ONSET_PEAK_FRAMES,
                                  pre_avg=ONSET_AVERAGE_FRAMES, post_avg=ONSET_AVERAGE_FRAMES, delta=ONSET_DELTA,
                                  wait=ONSET_WAIT_FRAMES).astype(int)


def onset_patches(mel: np.ndarray, frames: np.ndarray) -> np.ndarray:
    """What the sound classifier hears at each onset (onsets x 2 x MEL_BANDS x PATCH_FRAMES, float32 from 0 to 1): the
    mel spectrum in dB from PATCH_BEFORE frames before the onset, against the patch's loudest bin over 80 dB, and what
    is new, how far each bin rises over the loudest of the patch's first PRIOR_FRAMES frames (the 2048-sample window
    reaches 4 frames ahead, so those are the last ones the onset does not touch), over 40 dB."""
    decibels = 10 * np.log10(np.asarray(mel, dtype=np.float32) + 1e-10)
    padded = np.pad(decibels, ((0, 0), (PATCH_BEFORE, PATCH_FRAMES)), constant_values=-100.0)
    frames = np.asarray(frames, dtype=int)
    windows = np.lib.stride_tricks.sliding_window_view(padded, PATCH_FRAMES, axis=1)[:, frames].transpose(1, 0, 2)
    loudest = windows.max(axis=(1, 2), keepdims=True)
    level = np.clip((windows - loudest) / 80.0 + 1.0, 0.0, 1.0)
    prior = windows[:, :, :PRIOR_FRAMES].max(axis=2, keepdims=True)
    rise = np.clip((windows - prior) / 40.0, 0.0, 1.0)
    return np.stack([level, rise], axis=1).astype(np.float32)


def find_onsets(mel: np.ndarray, samples: np.ndarray | None = None,
                floor_dbfs: float = drum_hits.FLOOR_DBFS) -> tuple[np.ndarray, np.ndarray]:
    """The onset frames that pass the gate (`gate_onsets`) and the strength of each one: what starts there, summed
    over the bands. With the track's `samples`, an onset whose peak is under `floor_dbfs` is dropped too."""
    frames = detect_onsets(mel)
    vectors = onset_vectors(positive_flux(mel), frames)
    kept = gate_onsets(vectors)
    if samples is not None:
        kept &= onset_peaks(samples, frames) >= floor_dbfs
    return frames[kept], vectors[kept].sum(axis=1)


def onset_peaks(samples: np.ndarray, frames: np.ndarray) -> np.ndarray:
    """The peak of each onset in dBFS, from drum_hits.PEAK_BEFORE_SECONDS before it to PEAK_AFTER_SECONDS after, like
    the drum hits."""
    before = int(drum_hits.PEAK_BEFORE_SECONDS * SAMPLE_RATE)
    after = int(drum_hits.PEAK_AFTER_SECONDS * SAMPLE_RATE)
    peaks = np.full(len(frames), drum_hits.SILENCE_DBFS)
    for index, frame in enumerate(frames):
        start = int(frame) * HOP_LENGTH
        window = samples[max(0, start - before):start + after]
        peak = float(np.max(np.abs(window))) if window.size else 0.0
        if peak > 0:
            peaks[index] = 20 * np.log10(peak)
    return peaks


def onset_vectors(flux: np.ndarray, frames: np.ndarray) -> np.ndarray:
    """What starts at each onset: the flux of each band summed over ATTACK_FRAMES (onsets x bands)."""
    total = flux.shape[1]
    return np.array([flux[:, max(0, frame + ATTACK_FRAMES[0]):min(total, frame + ATTACK_FRAMES[1])].sum(axis=1)
                     for frame in frames]).reshape(len(frames), flux.shape[0])


def gate_onsets(vectors: np.ndarray) -> np.ndarray:
    """The onsets within ONSET_GATE_DB of the strong ones (by what starts at each)."""
    if not len(vectors):
        return np.zeros(0, dtype=bool)
    strength = 20 * np.log10(vectors.sum(axis=1) + 1e-12)
    return strength >= np.percentile(strength, REFERENCE_PERCENTILE) - ONSET_GATE_DB


def velocities_of(levels: np.ndarray) -> np.ndarray:
    """MIDI intensity of each hit from its strength against the strong hits of its lane."""
    reference = np.percentile(levels, REFERENCE_PERCENTILE) if levels.size else 1.0
    decibels = 20 * np.log10(levels / max(reference, 1e-12) + 1e-12)
    velocity = REFERENCE_VELOCITY + decibels * (REFERENCE_VELOCITY - 1) / VELOCITY_RANGE_DB
    return np.clip(np.round(velocity), 1, MAX_VELOCITY).astype(int)


def drum_numbers(samples: np.ndarray, starts: np.ndarray, count: int) -> np.ndarray:
    """Which drum of the lane each hit is (1 the highest), by the fundamental of its first 80 ms, grouped like the toms
    (up to `count` drums)."""
    if count <= 1 or not len(starts):
        return np.ones(len(starts), dtype=int)
    frequencies = [drum_hits.tom_fundamental(samples, SAMPLE_RATE, float(start)) for start in starts]
    groups = np.array(drum_hits.group_toms(frequencies))
    found = int(groups.max()) + 1
    numbers = found - groups  # group 0 is the lowest: the highest drum is 1
    return np.minimum(numbers, count) if found > count else numbers


@dataclass(frozen=True)
class PercussionLanes:
    """The result: the hits (sorted), per lane id how many hits it has and, per lane of a family (`[[family]]`), how
    many of its hits each instrument of the family is the most likely one of (the instrument's lane id)."""

    hits: list[PercussionHit]
    lanes: dict[str, int]
    family_instruments: dict[str, dict[str, int]] = field(default_factory=dict)


def ignore_count(done: int, total: int) -> None:
    """For callers that do not show how many onsets have been heard."""


def transcribe_percussion(samples: np.ndarray, sample_rate: int, classifier: SoundClassifier,
                          on_count: Callable[[int, int], None] = ignore_count,
                          floor_dbfs: float = drum_hits.FLOOR_DBFS) -> PercussionLanes:
    """Every sound of a mono track in its lane: named by `classifier` or numbered when it does not know it. Onsets
    whose peak is under `floor_dbfs` are noise. `on_count(done, total)` hears how many onsets it has heard."""
    if sample_rate != SAMPLE_RATE:
        samples = librosa.resample(samples, orig_sr=sample_rate, target_sr=SAMPLE_RATE)
    samples = np.asarray(samples, dtype=np.float32)
    mel = mel_power(samples)
    frames, strengths = find_onsets(mel, samples, max(floor_dbfs, drum_hits.FLOOR_DBFS))
    times = librosa.frames_to_time(frames, sr=SAMPLE_RATE, hop_length=HOP_LENGTH)
    judgement = judge_onsets(classifier, onset_patches(mel, frames), on_count)
    named, unnamed_lanes = name_onsets(classifier, judgement, strengths)
    hits: list[PercussionHit] = []
    families = percussion_sounds.load_families()
    probabilities = judgement.probabilities
    named_probabilities = np.concatenate(
        [probabilities, np.minimum(probabilities @ family_members(classifier.classes), 1.0)], axis=1)
    family_instruments: dict[str, dict[str, int]] = {}
    for index in np.flatnonzero(named.any(axis=0)):
        rows = np.flatnonzero(named[:, index])
        if index >= len(classifier.classes):
            family = families[index - len(classifier.classes)]
            notes = [family.gm_note] * len(rows)
            family_instruments[family.id] = instrument_votes(classifier.classes, probabilities[rows], family)
        else:
            class_name = classifier.classes[index]
            drums = drum_numbers(samples, times[rows], percussion_sounds.drum_count(class_name))
            notes = [percussion_sounds.sound_for(class_name, int(drum)).gm_note for drum in drums]
        hits.extend(PercussionHit(round(float(times[row]), 4), int(note), int(velocity),
                                  round(float(named_probabilities[row, index]), 3))
                    for row, note, velocity in zip(rows, notes, velocities_of(strengths[rows]), strict=True))
    for number, chosen in enumerate(unnamed_lanes, start=1):
        note = percussion_sounds.unknown_lane_note(number)
        hits.extend(PercussionHit(round(float(times[row]), 4), note, int(velocity))
                    for row, velocity in zip(chosen, velocities_of(strengths[chosen]), strict=True))
    merged = merge_same_lane_hits(hits)
    lanes: dict[str, int] = {}
    for hit in merged:
        lane = percussion_sounds.lane_of_note(hit.note)
        lanes[lane.id] = lanes.get(lane.id, 0) + 1
    return PercussionLanes(merged, lanes, family_instruments)


def instrument_votes(classes: tuple[str, ...], probabilities: np.ndarray,
                     family: percussion_sounds.PercussionFamily) -> dict[str, int]:
    """For the onsets of a family's lane (their class probabilities), how many each instrument of the family is the
    most likely one of: an onset votes for the lane of its most likely class among the family's."""
    members = [classes.index(name) for name in family.classes if name in classes]
    if not members or not len(probabilities):
        return {}
    winners = np.asarray(members)[np.argmax(probabilities[:, members], axis=1)]
    votes: dict[str, int] = {}
    for index in winners:
        lane = percussion_sounds.sound_for(classes[int(index)]).lane
        votes[lane] = votes.get(lane, 0) + 1
    return votes


def name_onsets(classifier: SoundClassifier, judgement: SoundJudgement,
                strengths: np.ndarray) -> tuple[np.ndarray, list[np.ndarray]]:
    """Which names each onset gets (onsets x columns: the classifier's classes, then the families of
    `percussion_sounds.load_families`) and the unnamed lanes (the onsets of each). The percussion onsets are grouped by
    sound (`group_onsets`) and a group names all its onsets (`group_column`): a lane says more than an onset alone.
    An onset keeps another class of its own only at SECOND_SOUND_PROBABILITY (a second sound at the same time); an
    onset of no named group keeps the classes it reaches the threshold of alone, and a class named fewer than
    MIN_LANE_HITS times and by no group is a stray. Small unsure lanes join an alike one (`merge_small_lanes`). The
    percussion onsets left without a name make the numbered lanes of their groups."""
    probabilities = judgement.probabilities
    class_count = len(classifier.classes)
    members = family_members(classifier.classes)
    own = classifier.names(probabilities)
    percussion = np.flatnonzero(own.any(axis=1) | (judgement.presence >= PRESENCE_THRESHOLD))
    named = np.zeros((len(probabilities), class_count + members.shape[1]), dtype=bool)
    groups = group_onsets(judgement.embeddings[percussion], strengths[percussion])
    group_columns = set()
    for group in np.unique(groups):
        rows = percussion[groups == group]
        column = group_column(probabilities[rows], members)
        if column is not None:
            named[rows, column] = True
            group_columns.add(column)
    second = own & (probabilities >= SECOND_SOUND_PROBABILITY)
    lone = ~named.any(axis=1, keepdims=True)
    named[:, :class_count] |= np.where(lone, own, second)
    for column in np.flatnonzero(named.any(axis=0)):
        if column not in group_columns and named[:, column].sum() < MIN_LANE_HITS:
            named[:, column] = False
    join_family_lanes(named, members, judgement.embeddings)
    merge_small_lanes(named, probabilities, members, judgement.embeddings, len(percussion))
    unnamed = ~named[percussion].any(axis=1)
    return named, unknown_lanes(percussion[unnamed], groups[unnamed], judgement.embeddings, len(percussion))


def family_members(classes: tuple[str, ...]) -> np.ndarray:
    """Which classes each family holds (classes x families)."""
    families = percussion_sounds.load_families()
    return np.array([[name in family.classes for family in families] for name in classes], dtype=bool).reshape(
        len(classes), len(families))


def group_column(probabilities: np.ndarray, members: np.ndarray) -> int | None:
    """The name of a group of onsets: its class (`lane_class`) when it is sure of it (on average FINE_SURE likely);
    else its family when the family is (on average FAMILY_PROBABILITY likely, the classes of the family together, and
    the most likely class of LANE_CLASS_AGREEMENT of the onsets is in it); else the unsure class, or None."""
    fine = lane_class(probabilities)
    if fine is not None and probabilities[:, fine].mean() >= FINE_SURE:
        return fine
    if members.shape[1]:
        family_probabilities = np.minimum(probabilities @ members, 1.0)
        best = int(np.argmax(family_probabilities.mean(axis=0)))
        agreeing = float(np.mean(members[np.argmax(probabilities, axis=1), best]))
        if family_probabilities[:, best].mean() >= FAMILY_PROBABILITY and agreeing >= LANE_CLASS_AGREEMENT:
            return probabilities.shape[1] + best
    return fine


def lane_centers(named: np.ndarray, embeddings: np.ndarray, columns: np.ndarray) -> np.ndarray:
    """The mean direction of the onsets of each lane (column), unit length."""
    vectors = embeddings / (np.linalg.norm(embeddings, axis=1, keepdims=True) + 1e-9)
    centers = np.array([vectors[named[:, column]].mean(axis=0) for column in columns]).reshape(len(columns), -1)
    return centers / (np.linalg.norm(centers, axis=1, keepdims=True) + 1e-9)


def join_family_lanes(named: np.ndarray, members: np.ndarray, embeddings: np.ndarray) -> None:
    """A lane of a class whose family has a lane too joins it when they sound alike (their centers less than
    FAMILY_JOIN_DISTANCE apart, cosine): the same instrument in 2 lanes, one sure of its name and one not. In place."""
    class_count = members.shape[0]
    for family in range(members.shape[1]):
        family_column = class_count + family
        if not named[:, family_column].any():
            continue
        columns = np.array([family_column] + [column for column in np.flatnonzero(members[:, family])
                                              if named[:, column].any()], dtype=int)
        centers = lane_centers(named, embeddings, columns)
        for column, center in zip(columns[1:], centers[1:], strict=True):
            if 1.0 - float(center @ centers[0]) < FAMILY_JOIN_DISTANCE:
                named[:, family_column] |= named[:, column]
                named[:, column] = False


def merge_small_lanes(named: np.ndarray, probabilities: np.ndarray, members: np.ndarray, embeddings: np.ndarray,
                      percussion_count: int) -> None:
    """A named lane (column) with fewer than SMALL_LANE_SHARE of the percussion onsets whose name is unsure (its hits
    on average below CONFIDENT_PROBABILITY) joins the most alike lane (embeddings) if that one's name is compatible
    (the same family); else its onsets lose the name. In place, smallest first."""
    class_count = probabilities.shape[1]
    vectors = embeddings / (np.linalg.norm(embeddings, axis=1, keepdims=True) + 1e-9)
    while True:
        columns = np.flatnonzero(named.any(axis=0))
        counts = named[:, columns].sum(axis=0)
        small = [column for column, count in sorted(zip(columns, counts, strict=True), key=lambda pair: pair[1])
                 if count < SMALL_LANE_SHARE * percussion_count
                 and (column >= class_count or probabilities[named[:, column], column].mean() < CONFIDENT_PROBABILITY)]
        if not small:
            return
        column = small[0]
        rows = np.flatnonzero(named[:, column])
        others = [other for other in columns if other != column]
        named[rows, column] = False
        if not others:
            return
        center = vectors[rows].mean(axis=0)
        likeness = [float(vectors[named[:, other]].mean(axis=0) @ center) for other in others]
        nearest = others[int(np.argmax(likeness))]
        if families_of_column(column, members) & families_of_column(nearest, members):
            named[rows, nearest] = True


def families_of_column(column: int, members: np.ndarray) -> set[int]:
    class_count = members.shape[0]
    if column >= class_count:
        return {column - class_count}
    return {int(family) for family in np.flatnonzero(members[column])}


def judge_onsets(classifier: SoundClassifier, patches: np.ndarray,
                 on_count: Callable[[int, int], None]) -> SoundJudgement:
    """The classifier's judgement of every patch, JUDGED_BLOCK at a time so that `on_count` hears the progress."""
    parts = [classifier.judge(patches[:0])]
    for start in range(0, len(patches), JUDGED_BLOCK):
        parts.append(classifier.judge(patches[start:start + JUDGED_BLOCK]))
        on_count(min(start + JUDGED_BLOCK, len(patches)), len(patches))
    return SoundJudgement(np.concatenate([part.probabilities for part in parts]),
                          np.concatenate([part.presence for part in parts]),
                          np.concatenate([part.embeddings for part in parts]))


def lane_class(probabilities: np.ndarray) -> int | None:
    """The class a group of unnamed onsets shares, or None: the most likely one on average, if it reaches
    LANE_CLASS_PROBABILITY on average and is the most likely of LANE_CLASS_AGREEMENT of the onsets (each onset alone
    was below its class's threshold, but a whole lane alike says more)."""
    mean = probabilities.mean(axis=0)
    best = int(np.argmax(mean))
    agreeing = float(np.mean(np.argmax(probabilities, axis=1) == best))
    return best if mean[best] >= LANE_CLASS_PROBABILITY and agreeing >= LANE_CLASS_AGREEMENT else None


def group_onsets(embeddings: np.ndarray, strengths: np.ndarray) -> np.ndarray:
    """The group of each onset (a number): average-linkage clustering of their embeddings by cosine distance up to
    GROUP_DISTANCE. At most MAX_CLUSTERED_ONSETS (the strongest) are clustered; the rest join the nearest group."""
    count = len(embeddings)
    if count < 2:
        return np.zeros(count, dtype=int)
    vectors = embeddings / (np.linalg.norm(embeddings, axis=1, keepdims=True) + 1e-9)
    clustered = np.sort(np.argsort(-strengths, kind="stable")[:MAX_CLUSTERED_ONSETS])
    tree = hierarchy.linkage(vectors[clustered], method="average", metric="cosine")
    groups = np.zeros(count, dtype=int)
    groups[clustered] = hierarchy.fcluster(tree, GROUP_DISTANCE, criterion="distance")
    loose = np.setdiff1d(np.arange(count), clustered)
    if loose.size:
        labels = np.unique(groups[clustered])
        centers = np.array([vectors[clustered[groups[clustered] == label]].mean(axis=0) for label in labels])
        groups[loose] = labels[np.argmax(vectors[loose] @ centers.T, axis=1)]
    return groups


def unknown_lanes(rows: np.ndarray, groups: np.ndarray, embeddings: np.ndarray,
                  percussion_count: int) -> list[np.ndarray]:
    """The numbered lanes of the unnamed onsets `rows` (their groups in `groups`), the one with most hits first: one
    per group, at most UNKNOWN_LANE_COUNT (the smallest join the most alike) and a group of fewer than MIN_LANE_HITS
    or SMALL_LANE_SHARE of the `percussion_count` onsets joins the most alike lane; none if no group is that big."""
    labels, sizes = np.unique(groups, return_counts=True)
    order = np.argsort(-sizes, kind="stable")
    least = max(MIN_LANE_HITS, SMALL_LANE_SHARE * percussion_count)
    big = [label for label in labels[order][:percussion_sounds.UNKNOWN_LANE_COUNT]
           if sizes[labels == label][0] >= least]
    if not big:
        return []
    vectors = embeddings[rows] / (np.linalg.norm(embeddings[rows], axis=1, keepdims=True) + 1e-9)
    centers = np.array([vectors[groups == label].mean(axis=0) for label in big])
    centers /= np.linalg.norm(centers, axis=1, keepdims=True) + 1e-9
    assigned = np.array([big.index(group) if group in big else -1 for group in groups], dtype=int)
    loose = np.flatnonzero(assigned < 0)
    assigned[loose] = np.argmax(vectors[loose] @ centers.T, axis=1)
    lanes = [rows[assigned == position] for position in range(len(big))]
    return sorted(lanes, key=len, reverse=True)


def merge_same_lane_hits(hits: list[PercussionHit]) -> list[PercussionHit]:
    """One hit per lane within SAME_HIT_SECONDS (the strongest): two components named alike give it twice."""
    kept: list[PercussionHit] = []
    last_by_lane: dict[str, int] = {}
    for hit in sorted(hits, key=lambda item: (item.start, -item.velocity)):
        lane = percussion_sounds.lane_of_note(hit.note).id
        previous = last_by_lane.get(lane)
        if previous is not None and hit.start - kept[previous].start < SAME_HIT_SECONDS:
            if hit.velocity > kept[previous].velocity:
                kept[previous] = hit
            continue
        last_by_lane[lane] = len(kept)
        kept.append(hit)
    return kept


def hits_to_notes(hits: list[PercussionHit]) -> list[dict]:
    """notes.json notes: each hit lasts until the next hit of its lane, at most HIT_SECONDS."""
    notes = []
    following: dict[str, float] = {}
    for hit in sorted(hits, key=lambda item: item.start, reverse=True):
        lane = percussion_sounds.lane_of_note(hit.note).id
        end = min(hit.start + HIT_SECONDS, following.get(lane, hit.start + HIT_SECONDS))
        following[lane] = hit.start
        notes.append({"pitch": hit.note, "start": hit.start, "end": round(max(end, hit.start + 0.001), 4),
                      "velocity": hit.velocity, "hand": None})
    return sorted(notes, key=lambda note: (note["start"], note["pitch"]))


# The percussion that plays with a drum kit (a cowbell, congas, a shaker): the lanes of the whole drums track that
# are not the kit's. A lane is a kit piece heard again when most of its hits fall on that piece's hits and the piece's
# hits fall on it too: a cowbell on every beat falls on the hi-hat, but most hi-hat hits have no cowbell.
KIT_ECHO_SHARE = 0.8
PIECE_ECHO_SHARE = 0.2
KIT_ECHO_SECONDS = 0.03
# A hit on a kit piece's hit (KIT_ECHO_SECONDS) is the kit heard again unless the classifier names a percussion
# instrument this surely; and a lane beside the kit is real only with this many hits and this share of the kit's.
BESIDE_KIT_PROBABILITY = 0.8
BESIDE_KIT_MIN_HITS = 8
BESIDE_KIT_SHARE = 0.08


def coinciding_share(starts: np.ndarray, others: np.ndarray) -> float:
    """The share of `starts` within KIT_ECHO_SECONDS of one of `others`."""
    if not len(starts):
        return 1.0
    if not len(others):
        return 0.0
    sorted_others = np.sort(np.asarray(others, dtype=np.float64))
    if len(sorted_others) == 1:
        nearest = np.abs(sorted_others[0] - starts)
    else:
        places = np.clip(np.searchsorted(sorted_others, starts), 1, len(sorted_others) - 1)
        nearest = np.minimum(np.abs(sorted_others[places - 1] - starts), np.abs(sorted_others[places] - starts))
    return float(np.mean(nearest <= KIT_ECHO_SECONDS))


def is_kit_echo(starts: np.ndarray, kit_pieces: dict[str, np.ndarray]) -> bool:
    """Whether a lane is a kit piece heard again: its hits and the piece's fall together (KIT_ECHO_SHARE of the lane's,
    PIECE_ECHO_SHARE of the piece's)."""
    return any(coinciding_share(starts, piece) >= KIT_ECHO_SHARE
               and coinciding_share(np.asarray(piece), starts) >= PIECE_ECHO_SHARE for piece in kit_pieces.values())


def percussion_beside_kit(lanes: PercussionLanes, kit_pieces: dict[str, np.ndarray]) -> PercussionLanes:
    """The lanes of a drums track that are not the kit (`kit_pieces`, the hit times of each piece): without the kit's
    own lanes (kick, snare, hi-hat...) nor those that repeat a piece (`is_kit_echo`); a hit on a piece's hit stays only
    if its name is sure (BESIDE_KIT_PROBABILITY, never in an unnamed lane), and a lane stays only with
    BESIDE_KIT_MIN_HITS hits and BESIDE_KIT_SHARE of the kit's. The unnamed ones left are numbered again from 1."""
    kit_times = np.concatenate([np.asarray(times, dtype=np.float64) for times in kit_pieces.values()] or [np.zeros(0)])
    least = max(BESIDE_KIT_MIN_HITS, BESIDE_KIT_SHARE * len(kit_times))
    by_lane: dict[str, list[PercussionHit]] = {}
    for hit in lanes.hits:
        by_lane.setdefault(percussion_sounds.lane_of_note(hit.note).id, []).append(hit)
    kept: list[PercussionHit] = []
    renumbered = 0
    for hits in by_lane.values():
        lane = percussion_sounds.lane_of_note(hits[0].note)
        starts = np.array([hit.start for hit in hits])
        if lane.kit_lane or is_kit_echo(starts, kit_pieces):
            continue
        on_kit = [coinciding_share(np.array([start]), kit_times) > 0 for start in starts]
        hits = [hit for hit, is_on_kit in zip(hits, on_kit, strict=True)
                if not is_on_kit or (not lane.is_unknown and hit.confidence >= BESIDE_KIT_PROBABILITY)]
        if len(hits) < least:
            continue
        if lane.is_unknown:
            renumbered += 1
            note = percussion_sounds.unknown_lane_note(renumbered)
            hits = [PercussionHit(hit.start, note, hit.velocity, hit.confidence) for hit in hits]
        kept.extend(hits)
    kept.sort(key=lambda hit: (hit.start, hit.note))
    counts: dict[str, int] = {}
    for hit in kept:
        lane_id = percussion_sounds.lane_of_note(hit.note).id
        counts[lane_id] = counts.get(lane_id, 0) + 1
    return PercussionLanes(kept, counts)
