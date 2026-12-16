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

import numpy as np

from zapada.audio.sound_network import SoundClassifier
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
# A hit of a track named after 2 lanes takes the lane the classifier names within this many seconds of it.
HIT_MATCH_SECONDS = 0.03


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
    vote of the classifier over its hits above the floor of the whole drums (`parent`)."""
    floor = drum_hits.parent_floor(*parent)
    votes = {}
    for track, (samples, sample_rate) in outputs.items():
        votes[track] = percussion_hits.transcribe_percussion(samples, sample_rate, classifier, floor_dbfs=floor).lanes
        on_track(len(votes), len(outputs))
    return assign_lanes(votes)


def lane_hits(samples: np.ndarray, sample_rate: int, lane: str, onsets: np.ndarray,
              levels: np.ndarray) -> list[drum_hits.DrumHit]:
    """Every hit of a track in its lane: with several drums (the open congas, the bongos) each hit on its drum by its
    pitch, like the toms of a kit."""
    notes = percussion_sounds.lane_notes(lane)
    if len(notes) > 1 and len(onsets):
        groups = drum_hits.group_toms([drum_hits.tom_fundamental(samples, sample_rate, onset) for onset in onsets])
        found = max(groups) + 1
        # Group 0 is the lowest and the notes go from the highest drum, like `percussion_hits.drum_numbers`.
        drums = [min(found - 1 - group, len(notes) - 1) for group in groups]
    else:
        drums = [0] * len(onsets)
    return [drum_hits.DrumHit(round(float(onset), 4), notes[drum], float(level))
            for onset, level, drum in zip(onsets, levels, drums, strict=True)]


def heard_lanes(onsets: np.ndarray, lanes: tuple[str, ...], heard: list[percussion_hits.PercussionHit]) -> list[str]:
    """The lane of each onset of a track named after `lanes`: the first of them the classifier named within
    HIT_MATCH_SECONDS of it (`heard`), otherwise the track's first lane."""
    starts = np.array([hit.start for hit in heard], dtype=np.float64)
    heard_lane = [found.id if (found := percussion_sounds.lane_of_note(hit.note)) is not None else ""
                  for hit in heard]
    chosen = []
    for onset in onsets:
        near = np.flatnonzero(np.abs(starts - onset) <= HIT_MATCH_SECONDS) if len(starts) else []
        chosen.append(next((heard_lane[index] for index in near if heard_lane[index] in lanes), lanes[0]))
    return chosen


def transcribe_outputs(outputs: Mapping[str, tuple[np.ndarray, int]], lanes: Mapping[str, tuple[str, ...]],
                       parent: tuple[np.ndarray, int], classifier: SoundClassifier | None,
                       on_track: Callable[[int, int], None] = ignore_progress) -> tuple[list[dict], dict[str, int]]:
    """The notes of the kept tracks (`outputs`, each with the lanes it holds, `percussion_tracks.held_lanes`), each
    transcribed on its own without the echo of the others and above the floor of the whole drums (`parent`), and how
    many hits each lane has. The `classifier` tells the 2 lanes of a track apart (None when no track has 2)."""
    floor = drum_hits.parent_floor(*parent)
    found = drum_hits.detect_track_hits(dict(outputs), on_track, floor)
    notes: list[dict] = []
    counts: dict[str, int] = {}
    for track, (gated, reference) in found.items():
        samples, sample_rate = outputs[track]
        held = lanes[track]
        if len(held) > 1:
            heard = percussion_hits.transcribe_percussion(samples, sample_rate, classifier, floor_dbfs=floor).hits
            onset_lanes = np.array(heard_lanes(gated.onsets, held, heard))
        else:
            onset_lanes = np.full(len(gated.onsets), held[0])
        for lane in held:
            chosen = onset_lanes == lane
            hits = lane_hits(samples, sample_rate, lane, gated.onsets[chosen], gated.levels[chosen])
            notes += drum_hits.hits_to_notes(hits, reference)
            counts[lane] = len(hits)
    return sorted(notes, key=lambda note: (note["start"], note["pitch"])), counts
