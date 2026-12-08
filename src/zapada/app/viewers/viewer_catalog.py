"""Qué visor muestra cada parte (VIS-04), sin interfaz: el nativo de su instrumento primero y después los demás para
"leer en otro instrumento", con el motivo de los que no sirven para esa parte.

Los visores de hoy son los del escenario (`view_state.VIEWERS`): piano, pentagrama, rollo, tablatura, los de
cuerdas de F9a (guitarra, bajo, ukelele y frotadas, `string_viewer`), los de digitación de F9b (llaves, pistones,
vara, armónica y bandoneón, `fingering_lines`) y los de F9c: batería, voz y karaoke. El karaoke muestra la letra de
la obra y sirve para cualquier parte; la batería, solo para las partes sin altura (sus golpes), y los demás, solo
para las partes con altura. El nativo sale de la familia del instrumento de la parte (`NATIVE_VIEWER_BY_FAMILY`),
salvo los de cuerdas y los de digitación, que salen de la ficha (`string_viewer_of` y `fingering_viewer_for`), y los
que van por ficha (`NATIVE_VIEWER_BY_INSTRUMENT`: los genéricos y la batería). Un nativo que no sirve para la parte
(la percusión sin altura en el piano) pasa al rollo. Punto de extensión de F9: cada visor de familia nuevo suma su id
a `view_state.VIEWERS`, su entrada acá en `NATIVE_VIEWER_BY_FAMILY` (o por ficha en `family_viewer_of`) y su regla
en `viewer_block_reason`, y su panel en `stage.Stage`; el menú, el guardado por obra y la exportación lo toman de acá.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import cache

from zapada.app.viewers.winds.fingering_lines import (
    FINGERING_VIEWERS,
    HARMONICA_VIEWER,
    VALVES_VIEWER,
    WOODWIND_VIEWER,
    fingering_viewer_for,
)
from zapada.app.work.view_state import STRING_VIEWERS, VIEWERS, StageSlot
from zapada.instruments.catalog import InstrumentNotFoundError, load_catalog
from zapada.instruments.model import Instrument
from zapada.separation.stems import PIANO_STEM
from zapada.works.parts import MIX_PART, Part

PIANO_VIEWER, STAFF_VIEWER, ROLL_VIEWER, TABLATURE_VIEWER = VIEWERS[:4]
GUITAR_VIEWER, BASS_VIEWER, UKULELE_VIEWER, BOWED_VIEWER = STRING_VIEWERS
DRUM_VIEWER, VOICE_VIEWER, KARAOKE_VIEWER = VIEWERS[-3:]
# Grupos de los visores de cuerdas, por la ficha (agregar un instrumento es agregar una ficha, VIS-01): con trastes,
# es bajo si su cuerda más grave está en E1 o más abajo, guitarra si tiene 6 cuerdas o más y si no ukelele (el visor
# de las cuerdas pulsadas chicas: mandolina, charango, cuatro, banjo, cavaquinho, bouzouki); frotadas, el violín.
BASS_LOWEST_STRING = 28
GUITAR_MIN_STRINGS = 6
NATIVE_VIEWER_BY_FAMILY = {
    "keyboard": PIANO_VIEWER,
    "fretted": TABLATURE_VIEWER,
    # Las láminas (marimba, xilófono, vibráfono, glockenspiel) y los timbales sinfónicos en el teclado (VIS-24); la
    # percusión sin altura no sirve en el piano y pasa al rollo, salvo la batería, que tiene su visor por ficha.
    "percussion": PIANO_VIEWER,
    "generic": ROLL_VIEWER,
    "voice": VOICE_VIEWER,
    "woodwind": WOODWIND_VIEWER,
    "brass": VALVES_VIEWER,
    "bowed": STAFF_VIEWER,
    "harmonica": HARMONICA_VIEWER,
}
NATIVE_VIEWER_BY_INSTRUMENT = {"staff": STAFF_VIEWER, "tablature": TABLATURE_VIEWER, "roll": ROLL_VIEWER,
                               "drum-kit": DRUM_VIEWER}
# Instrumento con el que la tablatura lee una parte que no es de cuerdas con trastes.
DEFAULT_TABLATURE_INSTRUMENT = "guitar"
# Visores que necesitan alturas: una parte sin altura (batería) se ve en el rollo, que la muestra por pieza, y en el
# visor de batería, que solo sirve para esas partes.
PITCHED_VIEWERS = (PIANO_VIEWER, STAFF_VIEWER, TABLATURE_VIEWER, *STRING_VIEWERS, *FINGERING_VIEWERS, VOICE_VIEWER)
UNPITCHED_VIEWERS = (DRUM_VIEWER,)
REASON_NEEDS_PITCHES = "viewer-needs-pitches"
REASON_NEEDS_HITS = "viewer-needs-hits"
REASON_ALREADY_SHOWN = "viewer-already-shown"
GENERIC_FAMILY = "generic"
PERCUSSION_FAMILY = "percussion"


@dataclass(frozen=True)
class ViewerChoice:
    """Una opción del menú Visor: `reason` es por qué no se puede elegir (vacío si se puede)."""

    viewer: str
    is_native: bool
    reason: str = ""

    @property
    def is_available(self) -> bool:
        return not self.reason


@cache
def find_instrument(instrument_id: str) -> Instrument | None:
    try:
        return load_catalog().get(instrument_id)
    except InstrumentNotFoundError:
        return None


def instrument_family(instrument_id: str) -> str:
    instrument = find_instrument(instrument_id)
    return instrument.family if instrument is not None else GENERIC_FAMILY


def is_pitched_instrument(instrument_id: str) -> bool:
    """La batería y la percusión sin altura no tienen notas que leer en un teclado o un pentagrama. Un instrumento
    sin rango fijo de otra familia (el sintetizador, el acordeón a botones) sí tiene alturas."""
    instrument = find_instrument(instrument_id)
    return instrument is None or instrument.family != PERCUSSION_FAMILY or instrument.is_pitched


def string_viewer_of(instrument: Instrument | None) -> str:
    """El visor de cuerdas de una ficha (vacío si no es de cuerdas)."""
    if instrument is None or not instrument.strings:
        return ""
    if instrument.family == "bowed":
        return BOWED_VIEWER
    if instrument.family != "fretted":
        return ""
    if min(instrument.strings) <= BASS_LOWEST_STRING:
        return BASS_VIEWER
    return GUITAR_VIEWER if len(instrument.strings) >= GUITAR_MIN_STRINGS else UKULELE_VIEWER


def string_viewer_instruments(viewer: str) -> list[Instrument]:
    """Las fichas que lee un visor de cuerdas, en el orden del catálogo."""
    return [instrument for instrument in load_catalog().instruments if string_viewer_of(instrument) == viewer]


def string_viewer_instrument(viewer: str, part_instrument_id: str, chosen_id: str = "") -> Instrument:
    """La ficha con la que un visor de cuerdas lee la parte: la elegida si es de su grupo, si no la de la parte si
    es de su grupo y, si no, la del id del visor (guitarra, bajo de 4, ukelele o violín)."""
    for instrument_id in (chosen_id, part_instrument_id):
        instrument = find_instrument(instrument_id) if instrument_id else None
        if string_viewer_of(instrument) == viewer:
            return instrument
    return find_instrument(viewer)


def family_viewer_of(instrument: Instrument) -> str:
    """El visor propio de una ficha: el de cuerdas o el de digitación (los metales de vara y el bandoneón tienen el
    suyo aunque su familia tenga otro); vacío si no tiene."""
    return string_viewer_of(instrument) or fingering_viewer_for(instrument) or ""


def native_viewer(instrument_id: str) -> str:
    if instrument_id in NATIVE_VIEWER_BY_INSTRUMENT:
        return NATIVE_VIEWER_BY_INSTRUMENT[instrument_id]
    instrument = find_instrument(instrument_id)
    viewer = family_viewer_of(instrument) if instrument is not None else ""
    if viewer:
        return viewer
    viewer = NATIVE_VIEWER_BY_FAMILY.get(instrument_family(instrument_id), ROLL_VIEWER)
    return viewer if not viewer_block_reason(viewer, instrument_id) else ROLL_VIEWER


def viewer_block_reason(viewer: str, instrument_id: str) -> str:
    """Por qué un visor no sirve para una parte con ese instrumento (vacío si sirve)."""
    is_pitched = is_pitched_instrument(instrument_id)
    if viewer in PITCHED_VIEWERS and not is_pitched:
        return REASON_NEEDS_PITCHES
    if viewer in UNPITCHED_VIEWERS and is_pitched:
        return REASON_NEEDS_HITS
    return ""


def viewer_choices(instrument_id: str, shown_elsewhere: tuple[str, ...] = ()) -> list[ViewerChoice]:
    """Las opciones del menú Visor para una parte: la nativa primero y las demás en el orden de VIEWERS. Un visor
    que ya está en el otro lugar del escenario no se repite."""
    native = native_viewer(instrument_id)
    ordered = [native] + [viewer for viewer in VIEWERS if viewer != native]
    choices = []
    for viewer in ordered:
        reason = viewer_block_reason(viewer, instrument_id)
        if not reason and viewer in shown_elsewhere:
            reason = REASON_ALREADY_SHOWN
        choices.append(ViewerChoice(viewer, viewer == native, reason))
    return choices


def tablature_instrument(instrument_id: str) -> Instrument:
    """La ficha con la que la tablatura lee la parte: la suya si es de cuerdas con trastes, si no la guitarra."""
    instrument = find_instrument(instrument_id)
    if instrument is not None and instrument.family == "fretted" and instrument.strings:
        return instrument
    return load_catalog().get(DEFAULT_TABLATURE_INSTRUMENT)


def user_track(parts: list[Part], play_along_track: str | None) -> str:
    """La parte del usuario: la de Yo toco si la obra la tiene; si no, la de piano; si no, la primera."""
    tracks = [part.track for part in parts]
    if play_along_track in tracks:
        return play_along_track
    for track in (PIANO_STEM, MIX_PART):
        if track in tracks:
            return track
    return tracks[0] if tracks else MIX_PART


def resolve_part(parts: list[Part], slot: StageSlot, play_along_track: str | None) -> Part | None:
    """La parte que muestra un lugar del escenario (vacío es la del usuario); None si la obra ya no la tiene."""
    track = slot.part or user_track(parts, play_along_track)
    return next((part for part in parts if part.track == track), None)


def is_main_part(part: Part | None) -> bool:
    """La parte de piano o de la mezcla se lee de las fuentes de notas de la obra (Fuente y Comparar del piano); las
    demás, de su transcripción por pista."""
    return part is None or part.track in (PIANO_STEM, MIX_PART)


def split_viewer(slots: tuple[StageSlot, ...], instrument_id: str = "piano") -> str:
    """El visor que se suma al dividir: el pentagrama junto al piano, y si no el primero libre que sirva para la parte
    (la batería suma el rollo)."""
    used = {slot.viewer for slot in slots}
    preferred = (STAFF_VIEWER,) if PIANO_VIEWER in used else (PIANO_VIEWER, STAFF_VIEWER)
    candidates = [viewer for viewer in (*preferred, *VIEWERS) if viewer not in used]
    return next((viewer for viewer in candidates if not viewer_block_reason(viewer, instrument_id)), candidates[0])
