"""A band's track tree without a work folder: vocals with their lead and backing, drums read as percussion with 6
instruments (or split by DrumSep into 3 tracks, `split_band_tree`), bass, guitar, piano, and Brass and Woodwinds as two
families of the background mix. For the tests and the screenshots of the Tracks panel."""
from __future__ import annotations

from curated_work import curation_payload, stem_curation_part
from test_track_groups import family, leaf

from zapada.audio.track_tree import TrackNode, build_track_tree
from zapada.separation.curated_tracks import build_curated_tracks
from zapada.separation.grouping import DEFAULT_GROUPING, GroupingSettings
from zapada.separation.stems import ALL_STEMS, StemEntry, StemsManifest

MANIFEST = StemsManifest(44100, [StemEntry(name, f"{name}.flac", "test", -20.0) for name in ALL_STEMS])
LEVELS = {name: -6.0 for name in ("vocals", "drums", "bass", "guitar", "piano", "other")}
PERCUSSION_LANES = {"shakers": 390, "cowbell-agogo": 402, "hand-drums": 369, "claves-wood-block": 120,
                    "congas": 80, "timbales": 60}
# The drums split by DrumSep as percussion: the kept tracks, each named by the lane its hits voted (percussion.json).
SPLIT_PERCUSSION = {"toms": ("hand-drums",), "snare": ("cowbell-agogo",), "hi_hat": ("shakers",)}
SPLIT_MANIFEST = StemsManifest(44100, [entry for entry in MANIFEST.stems
                                       if entry.name not in ("kick", "ride", "crash")], split_sources=["drums"])


def band_payload(verdict: str = "percussion", *decisions: dict) -> dict:
    """curation.json of the band: Brass (Trumpet, Trombone) and Woodwinds (Saxophone, Flute) told apart, and the drums
    heard as `verdict` (drum-kit, percussion or doubtful)."""
    brass = family(leaf("brass", "Brass", "brass"), [leaf("trumpet", "Trumpet", "brass", "Trumpet in B flat"),
                                                     leaf("trombone", "Trombone", "brass", "Trombone")], 0.9)
    woodwinds = family(leaf("woodwind", "Woodwinds", "woodwind"), [leaf("saxophone", "Saxophone", "woodwind"),
                                                                   leaf("flute", "Flute", "woodwind", "Flute")], 0.9)
    payload = curation_payload(with_question=False)
    payload["units"] = [brass, woodwinds]
    payload["questions"] = []
    payload["heads"] += [{"key": f"other/{head}", "head": head, "stem": "other", "level_db": -8.0, "input_db": -25.9,
                          "file": f"heads/other/{head}.flac"}
                         for head in ("brass", "trumpet", "trombone", "saxophone", "flute")]
    payload["user_decisions"] = list(decisions)
    return {**payload, **stem_curation_part(LEVELS, (), verdict)}


def band_curated(verdict: str = "percussion", *decisions: dict, grouping: GroupingSettings = DEFAULT_GROUPING):
    return build_curated_tracks(band_payload(verdict, *decisions), grouping)


def band_tree(verdict: str = "percussion", *decisions: dict, grouping: GroupingSettings = DEFAULT_GROUPING,
              lanes: dict[str, int] | None = None) -> tuple[TrackNode, ...]:
    curated = band_curated(verdict, *decisions, grouping=grouping)
    return build_track_tree(MANIFEST, frozenset(), curated, percussion_lanes=PERCUSSION_LANES if lanes is None
                            else lanes)


def split_band_tree(*decisions: dict) -> tuple[TrackNode, ...]:
    """The band's tree with its percussion split by DrumSep: Hand drums, Cowbell or agogo and Shakers or tambourine
    as tracks of their own inside the drums."""
    return build_track_tree(SPLIT_MANIFEST, frozenset(), band_curated("percussion", *decisions),
                            percussion_lanes=PERCUSSION_LANES, percussion_tracks=SPLIT_PERCUSSION)
