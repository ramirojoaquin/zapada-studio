"""Section labels by repetition of the harmony and the lyrics (no model).

Sections are grouped by how they sound (bar features) and by their chord sequence. Among what repeats, the lyrics
decide: what repeats music and lyrics is the chorus (the one that repeats most with lyrics); what repeats music with
different lyrics are the verses. What does not repeat is read by its position: the intro and the outro without
lyrics, the bridge (new lyrics between choruses) and the solo (music without lyrics in the middle).
"""
from __future__ import annotations

import difflib
import itertools
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.spatial.distance import squareform

LABELS = ("intro", "verse", "chorus", "bridge", "solo", "outro")
MUSIC_WEIGHT = 0.55
HARMONY_WEIGHT = 0.45
# Distance (0 to 1) below which 2 sections are the same music.
GROUP_DISTANCE = 0.3
# Minimum words of a section for its lyrics to count, and minimum similarity to say the lyrics repeat.
MIN_LYRIC_WORDS = 4
REPEATED_LYRICS = 0.5


@dataclass(frozen=True)
class SectionBars:
    """A section as a range of bars [first_bar, end_bar)."""

    first_bar: int
    end_bar: int


@dataclass(frozen=True)
class LabeledSection:
    first_bar: int
    end_bar: int
    label: str
    group: int


def normalize_words(text: str) -> list[str]:
    return ["".join(character for character in word.lower() if character.isalnum()) for word in text.split()
            if any(character.isalnum() for character in word)]


def sequence_similarity(first: Sequence, second: Sequence) -> float:
    if not first or not second:
        return 0.0
    return difflib.SequenceMatcher(None, first, second, autojunk=False).ratio()


def section_feature(features: np.ndarray, section: SectionBars) -> np.ndarray:
    mean = features[section.first_bar:section.end_bar].mean(axis=0)
    return mean / max(float(np.linalg.norm(mean)), 1e-9)


def music_distances(features: np.ndarray, sections: Sequence[SectionBars], bar_chords: Sequence[str]) -> np.ndarray:
    """Distance 0 to 1 between all sections: average sound and chord sequence (without the harmony, only the sound)."""
    count = len(sections)
    means = [section_feature(features, section) for section in sections]
    distances = np.zeros((count, count))
    for first, second in itertools.combinations(range(count), 2):
        sound = 1.0 - float(means[first] @ means[second])
        chords_first = list(bar_chords[sections[first].first_bar:sections[first].end_bar])
        chords_second = list(bar_chords[sections[second].first_bar:sections[second].end_bar])
        if any(chords_first) and any(chords_second):
            harmony = 1.0 - sequence_similarity(chords_first, chords_second)
            value = MUSIC_WEIGHT * sound + HARMONY_WEIGHT * harmony
        else:
            value = sound
        distances[first, second] = distances[second, first] = value
    return distances


def group_sections(distances: np.ndarray, threshold: float = GROUP_DISTANCE) -> list[int]:
    """Group of each section (0, 1, 2... in order of appearance) by average-linkage hierarchical clustering."""
    count = len(distances)
    if count == 1:
        return [0]
    clusters = fcluster(linkage(squareform(distances, checks=False), method="average"), threshold,
                        criterion="distance")
    order: dict[int, int] = {}
    return [order.setdefault(int(cluster), len(order)) for cluster in clusters]


def lyric_repetition(words: Sequence[list[str]], members: Sequence[int]) -> float | None:
    """Mean similarity between the lyrics of the members of a group that have lyrics; None if fewer than 2 have them."""
    sung = [words[member] for member in members if len(words[member]) >= MIN_LYRIC_WORDS]
    if len(sung) < 2:
        return None
    return float(np.mean([sequence_similarity(first, second) for first, second in itertools.combinations(sung, 2)]))


def choose_chorus_group(groups: Sequence[int], words: Sequence[list[str]], energy: Sequence[float]) -> int | None:
    """The chorus group: among those that repeat, the one with the most repeated lyrics (with lyrics) or the one with
    the most weight and energy (without them). None if nothing repeats or the repeated lyrics do not reach
    REPEATED_LYRICS."""
    candidates = {group: [index for index, value in enumerate(groups) if value == group] for group in set(groups)}
    repeated = {group: members for group, members in candidates.items() if len(members) >= 2}
    if not repeated:
        return None
    peak = max(energy) or 1.0
    scored: dict[int, float] = {}
    for group, members in repeated.items():
        repetition = lyric_repetition(words, members)
        weight = len(members) * float(np.mean([energy[member] for member in members])) / peak
        if repetition is not None:
            if repetition >= REPEATED_LYRICS:
                scored[group] = repetition + weight
        elif not any(len(words[member]) >= MIN_LYRIC_WORDS for member in members):
            scored[group] = weight - 1.0
    sung_anywhere = any(len(section_words) >= MIN_LYRIC_WORDS for section_words in words)
    if not scored:
        return None
    best = max(scored, key=scored.__getitem__)
    if sung_anywhere and scored[best] < 0:
        return None
    return best


def label_sections(sections: Sequence[SectionBars], groups: Sequence[int], words: Sequence[list[str]],
                   energy: Sequence[float]) -> list[LabeledSection]:
    """The label of each section. `words` is the lyrics of each one (normalized) and `energy`, its mean loudness."""
    count = len(sections)
    chorus_group = choose_chorus_group(groups, words, energy)
    sizes = {group: groups.count(group) for group in set(groups)}
    is_sung = [len(section_words) >= MIN_LYRIC_WORDS for section_words in words]
    chorus_indexes = [index for index in range(count) if chorus_group is not None and groups[index] == chorus_group]
    labels: list[str] = []
    for index in range(count):
        is_edge_candidate = count > 1 and not is_sung[index] and index not in chorus_indexes
        is_repeated = sizes[groups[index]] >= 2
        if is_edge_candidate and index == 0:
            labels.append("intro")
        elif is_edge_candidate and index == count - 1:
            labels.append("outro")
        elif index in chorus_indexes:
            labels.append("chorus")
        elif is_repeated:
            labels.append("verse" if is_sung[index] or not any(is_sung) else "solo")
        elif not is_sung[index]:
            labels.append("solo")
        elif chorus_indexes and chorus_indexes[0] < index < chorus_indexes[-1]:
            labels.append("bridge")
        elif chorus_indexes and index > chorus_indexes[-1]:
            labels.append("bridge" if index != count - 1 else "outro")
        else:
            labels.append("verse")
    return [LabeledSection(section.first_bar, section.end_bar, label, group)
            for section, label, group in zip(sections, labels, groups, strict=True)]
