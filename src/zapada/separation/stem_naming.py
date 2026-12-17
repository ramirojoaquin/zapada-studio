"""What our track instrument classifier hears in the 6 tracks of the first separation (vocals, drums, bass, guitar,
piano, other), the `naming` part of the `mix` of curation.json (docs/formats.md).

`curate-stems` judges each track on the CPU right after measuring it. A track is checked against what its name stands
for (`SEPARATED_COVERS`: the bass track holds a bass or a double bass, the piano track a piano or a digital piano) and
the result is stored per track: the scores, the labels it hears most, whether they agree with the name and, when the
classifier names something else, the instrument it suggests. It is a suggestion or a doubt, never a silent rename:
the track keeps its name, and only the instrument its notes are transcribed with follows the suggestion while the
person has not chosen another (`works.parts`). Without PyTorch or Qt: the engine (`engines/separation/track_names.py`)
listens and this module decides, so the rule is tested with scores.
"""
from __future__ import annotations

from zapada.separation.curation import SEPARATED_COVERS, TAXONOMY, ancestors, is_related
from zapada.separation.track_classifier import CLASSES, INSTRUMENTS, MIN_PRESENCE

# Windows that sound (of 24) a track needs for the classifier to judge it: the guitar track of a real work, nearly
# empty (-55 dB from the mix), gave 1 window that sounded and named it Winds with 0.87, which is noise.
MIN_WINDOWS = 4
# The confidence (the classifier's name, which it gives only above the precision threshold of its class) from which a
# name that refines the track's own is the instrument the track is transcribed with, and from which a name of another
# family is a doubt. Measured on a real work: the bass track heard as a double bass with 0.644 (the bass 0.03), the
# piano track heard as a piano 0.31 (keyboards 0.54, no name), the other track as bowed strings 0.78.
SUGGEST_CONFIDENCE = 0.6
# The labels stored as the ones it hears most.
TOP_COUNT = 3

VERDICT_AGREES = "agrees"
VERDICT_REFINES = "refines"
VERDICT_DISAGREES = "disagrees"


def default_head(stem: str) -> str | None:
    """The head the track's name stands for (the first it covers), None for a track that is no instrument (vocals,
    drums) or a mixture (other)."""
    return next((head for head in SEPARATED_COVERS.get(stem, ()) if head in CLASSES), None)


def covers(stem: str, head: str) -> bool:
    """Whether the track's name stands for `head`: one of the heads it covers, or a family of them (Keyboards for
    the piano track)."""
    return head in TAXONOMY and any(is_related(head, covered) for covered in SEPARATED_COVERS.get(stem, ())
                                    if covered in TAXONOMY)


def top_labels(scores: dict[str, float]) -> list[dict]:
    """The classes the classifier scores highest, instruments and families, the most likely first."""
    ranked = sorted((name for name in CLASSES if name in scores), key=lambda name: -scores[name])
    return [{"head": name, "score": round(float(scores[name]), 4)} for name in ranked[:TOP_COUNT]]


def judge_stem(stem: str, track: dict) -> dict:
    """The judgement of a track as the engine stores it: what the classifier gave (`track`: scores, presence, windows
    and its name if it is sure) with `top` (the labels it hears most), `agrees` (whether it hears what the name stands
    for; None when it cannot say: the track is no instrument, too little of it sounds or the classifier heard nothing)
    and, when it names another instrument or family with SUGGEST_CONFIDENCE or more, `suggestion` (a head and its
    confidence) with `verdict` ("refines": an instrument the name covers, a double bass in the bass track; "disagrees":
    anything else, a track named Bass that sounds like Winds)."""
    scores = track.get("scores")
    if not scores or not all(name in scores for name in CLASSES):
        return dict(track)
    judged = {**track, "top": top_labels(scores)}
    expected = default_head(stem)
    is_heard = int(track.get("windows", 0)) >= MIN_WINDOWS and float(track.get("presence", 0.0)) >= MIN_PRESENCE
    if expected is None or not is_heard:
        judged["agrees"] = None
        return judged
    best = max(INSTRUMENTS, key=lambda name: scores[name])
    named = (track.get("name") or {}).get("head")
    judged["agrees"] = covers(stem, named if named in TAXONOMY else best)
    confidence = float((track.get("name") or {}).get("confidence", 0.0))
    if named is not None and confidence >= SUGGEST_CONFIDENCE and named != expected and not is_family_of(stem, named):
        judged["suggestion"] = {"head": named, "confidence": round(confidence, 3)}
        judged["verdict"] = VERDICT_REFINES if covers(stem, named) else VERDICT_DISAGREES
        judged["agrees"] = covers(stem, named)
    return judged


def is_family_of(stem: str, head: str) -> bool:
    """Whether `head` is a family of the track's own head: it says less than the head, so it is no suggestion."""
    expected = default_head(stem)
    return expected is not None and head in ancestors(expected)


def judge_stems(naming: dict) -> dict:
    """The `naming` of the engine (`{"model", "tracks": {"mix/<stem>": ...}}`) with every track judged."""
    tracks = {key: judge_stem(key.partition("/")[2], track) for key, track in (naming.get("tracks") or {}).items()}
    return {**naming, "tracks": tracks}


def suggested_head(stem: str, naming: dict | None) -> str | None:
    """The head the classifier hears in the track when it refines the track's name (a double bass in the bass track):
    the instrument its notes are transcribed with unless the person chose another. None otherwise."""
    track = ((naming or {}).get("tracks") or {}).get(f"mix/{stem}") or {}
    suggestion = track.get("suggestion")
    if not suggestion or track.get("verdict") != VERDICT_REFINES or suggestion["head"] not in TAXONOMY:
        return None
    return str(suggestion["head"])


def doubtful_head(stem: str, naming: dict | None) -> str | None:
    """The head of another family the classifier hears in the track with SUGGEST_CONFIDENCE or more (a track named
    Bass that sounds like Winds): the track is doubtful. None otherwise."""
    track = ((naming or {}).get("tracks") or {}).get(f"mix/{stem}") or {}
    suggestion = track.get("suggestion")
    if not suggestion or track.get("verdict") != VERDICT_DISAGREES or suggestion["head"] not in TAXONOMY:
        return None
    return str(suggestion["head"])
