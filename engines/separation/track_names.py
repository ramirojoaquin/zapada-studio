"""Our track instrument classifier (zapada.separation.track_classifier) over the saved heads of the Mega: per head,
what it hears (the score of each class, the presence, the windows) and the name it gives, the `naming` part of
curation.json from which zapada.separation.track_naming suggests names. NumPy on the CPU, the model (a few MB,
downloaded the first time a separation needs it) loaded once for all the heads.

The names are a suggestion: if the model cannot be downloaded or verified, the separation goes on without them and
`naming` keeps the error code (docs/formats.md); reprocessing the step tries again.
"""
from __future__ import annotations

import sys
from pathlib import Path

from zapada.errors import CodedError
from zapada.runtime.model_downloads import load_models
from zapada.separation.track_classifier import (
    MODEL_ID,
    class_thresholds,
    judge_track,
    load_classifier,
    name_track,
    read_track,
)


def name_tracks(audios: dict[str, Path]) -> dict:
    """`{"model": file, "tracks": {key: judgement and name}}` of the heads' files (a head with no window that sounds
    has no scores and no name), or `{"model": file, "error": code, "tracks": {}}` if the model is not available."""
    model_file = load_models()[MODEL_ID].files[0].name
    if not audios:
        return {"model": model_file, "tracks": {}}
    try:
        classifier = load_classifier()
    except CodedError as error:
        print(f"Track names skipped: {error}", file=sys.stderr)
        return {"model": model_file, "error": error.info.code, "tracks": {}}
    thresholds = class_thresholds(classifier)
    tracks = {}
    for key, audio in audios.items():
        judgement = judge_track(classifier, read_track(audio))
        name = name_track(judgement, thresholds)
        tracks[key] = {**judgement.to_dict(), **({"name": name.to_dict()} if name is not None else {})}
    return {"model": model_file, "tracks": tracks}
