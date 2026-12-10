"""Languages the interface is translated into: the single list `zapada-studio update-translations` works from.

Each code maps to the target language lupdate writes in its zapada_<code>.ts. The app discovers languages from the
compiled .qm files, so a language only needs its entry here to get its .ts generated."""
from __future__ import annotations

TRANSLATION_TARGETS = {"es": "es_ES"}
