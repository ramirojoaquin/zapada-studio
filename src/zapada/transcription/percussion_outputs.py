"""Percussion split by DrumSep: which of its 6 tracks stay, what each one is called and its hits. Without Qt.

DrumSep was trained on drum kits, but on percussion it still pulls instruments apart by register and timbre: on the
real Latin work and the synthetic Latin mixes measured in docs/app.md ("Percussion split into tracks") the toms track
holds the congas and bongos (84 % of what it contains), the hi-hat track the shakers, the snare track the claves and
the cowbell, the kick track the bass drum. Its kit names say nothing about that, so with a percussion verdict:

1. Near-empty tracks go: a track NEAR_EMPTY_BELOW_DB or more below the whole drums track holds only the echo of the
   others (the empty kick of the Latin work, at -31.7 dB, gave 1704 invented hits).
2. Each kept track is named by voting with the percussion classifier (`percussion_hits.transcribe_percussion` over the
   track, with the floor of the whole drums): every named lane with NAME_FLOOR of its hits can name it. A lane names one
   track only, the one where it holds the largest share. A track takes its strongest lane, and the next one too
   ("Cowbell or agogo and Snare") unless the first has SOLE_NAME_RATIO times its hits; a track with no lane left is
   "Unidentified percussion".
3. Each kept track is transcribed on its own, every hit in its lane: the hit detector of the drum kit
   (`drum_hits.detect_track_hits`) without the echo of the other kept tracks and above the floor of the whole drums,
   so the congas come from the toms track instead of being looked for in the whole mix of percussion. In a track named
   after 2 lanes each hit goes to the one the classifier hears in it.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping

import librosa
import numpy as np

from zapada.audio.sound_network import SoundClassifier, SoundJudgement
from zapada.instruments import percussion_sounds
from zapada.transcription import drum_hits, percussion_hits

# A DrumSep track this far below the whole drums track (RMS, dB) is near empty. Measured (docs/app.md): the quietest
# track with an instrument of its own was the cowbell of a synthetic mix at -18.1 dB; the empty ones, from -26 dB (a
# second copy of the bongos, all of them also in the toms track) to -49 dB.
NEAR_EMPTY_BELOW_DB = 24.0
# A lane can name a track when it holds this share of the track's hits (those of unnamed lanes included), and a
# track's second lane names it too unless its first lane has SOLE_NAME_RATIO times its hits. Measured over the 14 kept
# tracks of docs/app.md ("Percussion split into tracks"): the congas tracks (49 % to 79 % hand drums, their next lane
# at most 21 %) keep one name; the snare track of the real Latin work (17 % cowbell or agogo, 14 % snare, 12 % claves
# or wood block, 44 % unnamed) and that of a synthetic mix (41 % claves or wood block, 24 % cowbell) take 2; the crash
# and ride of the real work, whose only named lane (27 % shakers) the hi-hat track names, are unidentified.
NAME_FLOOR = 0.12
SOLE_NAME_RATIO = 2.0
# A track named after a family ("Hand drums") is named after one of its instruments ("Congas") when that instrument is
# the most likely one of at least this share of the family's hits in the track: a DrumSep track holds one register,
# so a family lane in it is mostly one instrument the classifier was not sure enough of hit by hit. Measured
# (docs/app.md, "Percussion split into tracks"): the congas track of the real Latin work, 71 % congas; the tracks of
# congas alone of the synthetic mixes, 56 % to 92 %, and the one of congas and bongos, 51 %.
INSTRUMENT_SHARE = 0.6
# A hit of a track named after 2 lanes takes the lane the classifier names within this many seconds of it.
HIT_MATCH_SECONDS = 0.03
# A hit has to rise this many dB over what sounded just before it (`drum_hits.attack_rises`): a cymbal wash or a held
# note in a DrumSep track wavers under the hits of other tracks, and that is no hit of its own. Measured on the real
# Latin work against its reference (docs/app.md): the crash track's precision from 0.20 to 0.30 and the snare's from
# 0.94 to 0.98, the congas and the shaker the same; on the synthetic mixes, no change.
ATTACK_RISE_DB = 6.0
# A hit of a lane of several sounds is the lane's first one (the muted conga) unless another (the open conga) is this
# much more likely. Measured on the conga hits (docs/app.md, "Percussion split into tracks"), strokes right against
# the plain most likely class: the synthetic mixes 0.935 to 0.942, the real Latin work 0.752 to 0.761 (its open
# strokes on the right drum, 0.813 to 0.884).
STROKE_MARGIN = 0.1


def ignore_progress(done: int, total: int) -> None:
    """For callers that do not show how many tracks have been read."""


def kept_outputs(levels: Mapping[str, float], parent_db: float) -> list[str]:
    """The tracks (name to RMS level in dBFS) that are not near empty against the whole drums (`parent_db`), the
    loudest first."""
    kept = [track for track, level in levels.items() if level > parent_db - NEAR_EMPTY_BELOW_DB]
    return sorted(kept, key=lambda track: -levels[track])


def lane_shares(lanes: Mapping[str, int]) -> list[tuple[str, float]]:
    """The named lanes that can name a track, from the hits of each lane its transcription gave: those with at least
    NAME_FLOOR of the hits, with their share, the largest first. The unnamed lanes ("percussion-1") name nothing."""
    total = sum(lanes.values())
    if total <= 0:
        return []
    shares = [(lane, hits / total) for lane, hits in lanes.items()
              if not lane.startswith(percussion_sounds.UNKNOWN_LANE_PREFIX) and hits >= NAME_FLOOR * total]
    return sorted(shares, key=lambda pair: -pair[1])


def assign_lanes(votes: Mapping[str, Mapping[str, int]]) -> dict[str, tuple[str, ...]]:
    """The lanes each track is named after (`votes`: the hits per lane of each track, the loudest track first): every
    track first takes its strongest lane, the largest shares first, so a lane goes to the track where it weighs most;
    then a track whose next free lane is not outweighed SOLE_NAME_RATIO times takes it too. A track with no free lane
    is named after none. The result keeps the order of `votes`."""
    shares = {track: lane_shares(lanes) for track, lanes in votes.items()}
    taken: set[str] = set()
    chosen: dict[str, list[tuple[str, float]]] = {track: [] for track in votes}
    claims = sorted(((share, track, lane) for track, pairs in shares.items() for lane, share in pairs),
                    key=lambda claim: -claim[0])
    for share, track, lane in claims:
        if not chosen[track] and lane not in taken:
            chosen[track].append((lane, share))
            taken.add(lane)
    for track in sorted((track for track in votes if chosen[track]), key=lambda track: -chosen[track][0][1]):
        first_share = chosen[track][0][1]
        second = next(((lane, share) for lane, share in shares[track] if lane not in taken), None)
        if second is not None and first_share < SOLE_NAME_RATIO * second[1]:
            chosen[track].append(second)
            taken.add(second[0])
    return {track: tuple(lane for lane, _share in chosen[track]) for track in votes}


def name_outputs(outputs: Mapping[str, tuple[np.ndarray, int]], parent: tuple[np.ndarray, int],
                 classifier: SoundClassifier,
                 on_track: Callable[[int, int], None] = ignore_progress) -> dict[str, tuple[str, ...]]:
    """The lanes each kept track (`outputs`: name to mono samples and rate, the loudest first) is named after, by the
    vote of the classifier over its hits above the floor of the whole drums (`parent`); a family lane gives way to
    the instrument most of its hits are (`name_instruments`)."""
    floor = drum_hits.parent_floor(*parent)
    votes = {}
    instruments = {}
    for track, (samples, sample_rate) in outputs.items():
        heard = percussion_hits.transcribe_percussion(samples, sample_rate, classifier, floor_dbfs=floor)
        votes[track] = heard.lanes
        instruments[track] = heard.family_instruments
        on_track(len(votes), len(outputs))
    return name_instruments(assign_lanes(votes), instruments)


def name_instruments(lanes: Mapping[str, tuple[str, ...]],
                     instruments: Mapping[str, Mapping[str, Mapping[str, int]]]) -> dict[str, tuple[str, ...]]:
    """The lanes of each track (`lanes`) with each family lane replaced by the instrument that is the most likely one
    of INSTRUMENT_SHARE of its hits in that track (`instruments`: per track, per family lane, the hits each
    instrument's lane is the most likely of), unless another track is already named after that instrument."""
    named = {track: list(held) for track, held in lanes.items()}
    for track, held in named.items():
        for position, lane in enumerate(held):
            votes = instruments.get(track, {}).get(lane, {})
            total = sum(votes.values())
            if not total:
                continue
            instrument, count = max(votes.items(), key=lambda pair: pair[1])
            is_free = all(instrument not in other for other in named.values())
            if count >= INSTRUMENT_SHARE * total and is_free:
                held[position] = instrument
    return {track: tuple(held) for track, held in named.items()}


def lane_hits(samples: np.ndarray, sample_rate: int, lane: str, onsets: np.ndarray, levels: np.ndarray,
              classes: list[str] | None = None) -> list[drum_hits.DrumHit]:
    """Every hit of a track in its lane, each with the sound of its class (`classes`, one per hit, for a lane of
    several sounds such as the open and muted congas; otherwise the lane's notes) and on its drum by pitch when the
    class has several (the open congas, the bongos), like the toms of a kit."""
    if classes is None:
        notes = percussion_sounds.lane_notes(lane)
        drums = drum_numbers(samples, sample_rate, onsets, len(notes))
        chosen = [notes[drum - 1] for drum in drums]
    else:
        chosen = [0] * len(onsets)
        for name in dict.fromkeys(classes):
            rows = np.flatnonzero(np.array(classes) == name)
            drums = drum_numbers(samples, sample_rate, onsets[rows], percussion_sounds.drum_count(name))
            for row, drum in zip(rows, drums, strict=True):
                chosen[row] = percussion_sounds.sound_for(name, int(drum)).gm_note
    return [drum_hits.DrumHit(round(float(onset), 4), note, float(level))
            for onset, level, note in zip(onsets, levels, chosen, strict=True)]


def drum_numbers(samples: np.ndarray, sample_rate: int, onsets: np.ndarray, count: int) -> list[int]:
    """Which of `count` drums each hit is (1 the highest), by the pitch of its first 80 ms grouped like the toms."""
    if count <= 1 or not len(onsets):
        return [1] * len(onsets)
    groups = drum_hits.group_toms([drum_hits.tom_fundamental(samples, sample_rate, onset) for onset in onsets])
    found = max(groups) + 1
    # Group 0 is the lowest and drum 1 the highest, like `percussion_hits.drum_numbers`.
    return [min(found - group, count) for group in groups]


def heard_classes(judgement: SoundJudgement, classifier: SoundClassifier, lane: str) -> list[str] | None:
    """The class of each hit of a lane of several sounds (the muted and open congas): the lane's first class (the
    muted stroke, in the table's order) unless another is more likely by STROKE_MARGIN, as the classifier hears the
    hit in the whole drums (`judgement`: DrumSep sends the crack of a stroke and its body to different tracks); None
    for a lane of one sound."""
    names = [name for name in percussion_sounds.lane_classes(lane) if name in classifier.classes]
    if len(names) < 2:
        return None
    likely = judgement.probabilities[:, [classifier.classes.index(name) for name in names]].copy()
    likely[:, 0] += STROKE_MARGIN
    return [names[int(best)] for best in np.argmax(likely, axis=1)]


def judge_in_parent(classifier: SoundClassifier, parent_mel: np.ndarray, onsets: np.ndarray) -> SoundJudgement:
    """What the classifier hears in the whole drums (its mel spectrum) at each onset (seconds, flux peaks)."""
    frames = np.clip(np.round(np.asarray(onsets) * percussion_hits.SAMPLE_RATE / percussion_hits.HOP_LENGTH),
                     0, max(0, parent_mel.shape[1] - 1)).astype(int)
    return classifier.judge(percussion_hits.onset_patches(parent_mel, frames))


def heard_lanes(onsets: np.ndarray, lanes: tuple[str, ...], heard: list[percussion_hits.PercussionHit]) -> list[str]:
    """The lane of each onset of a track named after `lanes`: the first of them the classifier named within
    HIT_MATCH_SECONDS of it (`heard`; a hit of a family counts for its instruments and the other way round, since the
    track may be named after either, `name_instruments`), otherwise the track's first lane."""
    starts = np.array([hit.start for hit in heard], dtype=np.float64)
    heard_as = [lanes_of_note(hit.note) for hit in heard]
    chosen = []
    for onset in onsets:
        near = np.flatnonzero(np.abs(starts - onset) <= HIT_MATCH_SECONDS) if len(starts) else []
        chosen.append(next((lane for index in near for lane in heard_as[index] if lane in lanes), lanes[0]))
    return chosen


def lanes_of_note(note: int) -> tuple[str, ...]:
    """The lanes a heard note can stand for: its own, then, for a family's note, the lanes of the family's instruments,
    or, for an instrument's note, the lanes of the families it belongs to."""
    lane = percussion_sounds.lane_of_note(note)
    if lane is None:
        return ()
    family = percussion_sounds.family_of_note(note)
    if family is not None:
        return (lane.id, *dict.fromkeys(percussion_sounds.sound_for(name).lane for name in family.classes))
    sound = percussion_sounds.sound_of_note(note)
    if sound is None:
        return (lane.id,)
    return (lane.id, *(family.id for family in percussion_sounds.load_families() if sound.class_name in family.classes))


def transcribe_outputs(outputs: Mapping[str, tuple[np.ndarray, int]], lanes: Mapping[str, tuple[str, ...]],
                       parent: tuple[np.ndarray, int], classifier: SoundClassifier,
                       on_track: Callable[[int, int], None] = ignore_progress) -> tuple[list[dict], dict[str, int]]:
    """The notes of the kept tracks (`outputs`, each with the lanes it holds, `percussion_tracks.held_lanes`), each
    transcribed on its own without the echo of the others and above the floor of the whole drums (`parent`), and how
    many hits each lane has. Each hit starts where its attack rises (`drum_hits.attack_starts`). The `classifier`
    tells the 2 lanes of a track apart and, heard in the whole drums, the sounds of a lane (open or muted conga)."""
    floor = drum_hits.parent_floor(*parent)
    found = drum_hits.detect_track_hits(dict(outputs), on_track, floor)
    parent_samples, parent_rate = parent
    if parent_rate != percussion_hits.SAMPLE_RATE:
        parent_samples = librosa.resample(parent_samples, orig_sr=parent_rate, target_sr=percussion_hits.SAMPLE_RATE)
    parent_mel = percussion_hits.mel_power(np.asarray(parent_samples, dtype=np.float32))
    notes: list[dict] = []
    counts: dict[str, int] = {}
    for track, (gated, reference) in found.items():
        samples, sample_rate = outputs[track]
        held = lanes[track]
        starts = drum_hits.attack_starts(samples, sample_rate, gated.onsets)
        rising = drum_hits.attack_rises(samples, sample_rate, starts) >= ATTACK_RISE_DB
        gated, starts = gated.subset(rising), starts[rising]
        if len(held) > 1:
            heard = percussion_hits.transcribe_percussion(samples, sample_rate, classifier, floor_dbfs=floor).hits
            onset_lanes = np.array(heard_lanes(gated.onsets, held, heard))
        else:
            onset_lanes = np.full(len(gated.onsets), held[0])
        for lane in held:
            chosen = onset_lanes == lane
            classes = None
            if len(percussion_sounds.lane_classes(lane)) > 1 and chosen.any():
                classes = heard_classes(judge_in_parent(classifier, parent_mel, gated.onsets[chosen]), classifier,
                                        lane)
            hits = lane_hits(samples, sample_rate, lane, starts[chosen], gated.levels[chosen], classes)
            notes += drum_hits.hits_to_notes(hits, reference)
            counts[lane] = len(hits)
    return sorted(notes, key=lambda note: (note["start"], note["pitch"])), counts
