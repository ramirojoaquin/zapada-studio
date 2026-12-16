"""Whether the lyrics of a work can be sung by the synthetic voice, and why not: what the app shows in the source
control of the lead vocals before the `sing-lyrics` step runs. Light (no audio libraries), without Qt."""
from __future__ import annotations

from enum import StrEnum

from zapada.lyrics.document import read_lyrics_language
from zapada.separation.stems import LEAD_VOCALS_STEM
from zapada.singing.phonemizers import phonemizer_for
from zapada.works.work import WorkPaths

# The only track the voice sings: the melody of the lead vocals with the lyrics.
SUNG_TRACK = LEAD_VOCALS_STEM
NOTES_SOURCE = f"track-{SUNG_TRACK}"
# The credit the voice's terms ask for wherever what it sings is published (docs/licenses.md).
CREDIT = "Vocal: CHiAKi (DiffSinger)"


class SingingBlock(StrEnum):
    """Why the step cannot run yet: no lyrics, no lead vocals notes or a language the voice does not sing."""

    NONE = ""
    NO_LYRICS = "no-lyrics"
    NO_NOTES = "no-notes"
    LANGUAGE = "language"


def singing_block(paths: WorkPaths) -> SingingBlock:
    """What keeps the lyrics of the work from being sung (SingingBlock.NONE if they can be)."""
    lyrics = read_lyrics_language(paths.lyrics_file)
    if lyrics is None:
        return SingingBlock.NO_LYRICS
    if phonemizer_for(lyrics.code) is None:
        return SingingBlock.LANGUAGE
    if not paths.notes_file(NOTES_SOURCE).is_file():
        return SingingBlock.NO_NOTES
    return SingingBlock.NONE
