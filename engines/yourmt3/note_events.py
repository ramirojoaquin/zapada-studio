"""Raw YourMT3 events for the transcribe-track stage (TRN-06), with no torch dependencies.

The model writes notes with a GM program (instrument) and velocity, but the velocity it decodes is always 1: it does
not measure intensity. The events therefore carry a constant amplitude (AMPLITUDE) and the sensitivity (TRN-07) comes,
as with Transkun, from the presence of each note in the audio, not from a probability of the engine. The track is
already a separated instrument, so every pitched note is used, whatever program the model assigns to it; the drums it
sometimes decodes on a noisy track are discarded.
"""
from __future__ import annotations

from collections.abc import Iterable

ENGINE = "yourmt3"
# The model in the weights manifest (zapada/runtime/separation_models.json).
MODEL_ID = "yourmt3-moe-multi"
# The model (YPTF.MoE+Multi noPS) and the commit of the Space the code comes from (vendor_yourmt3/README.md).
ENGINE_VERSION = "moe-multi-nops+space-5e66c1e"
# Half of the scale: this engine has no intensity, so the app turns it into velocity 64 (127 times 0.5).
AMPLITUDE = 0.5


def find_events(notes: Iterable) -> list[dict]:
    """The pitched notes of YourMT3 (objects with onset, offset, pitch and is_drum) as events of the engine contract:
    `pitch`, `start`, `end` and `amplitude`, in order of start."""
    events = [{"pitch": int(note.pitch), "start": round(float(note.onset), 4), "end": round(float(note.offset), 4),
               "amplitude": AMPLITUDE}
              for note in notes if not note.is_drum and note.offset > note.onset]
    return sorted(events, key=lambda event: (event["start"], event["pitch"]))
