"""Árbol de pistas del mezclador y reglas de Yo toco, sin Qt.

`build_track_tree` es el único lugar que arma las pistas de una obra a partir de `stems.json`: Batería con sus
piezas, Voces con principal y coros, y el resto de las pistas de la mezcla. F7 suma acá las unidades curadas
(instrumentos aislados de `other`). Lo demás son reglas puras que usan el panel Pistas y el de Yo toco.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass

from zapada.mix_state import MixPreset, MixState, TrackSettings
from zapada.stems import STEMS_FROM_DRUMS, STEMS_FROM_VOCALS, StemsManifest

VOCALS = "vocals"
DRUMS = "drums"
OTHER = "other"
# Orden de las pistas de primer nivel en el panel (el de la maqueta aprobada).
TOP_LEVEL_ORDER = ("vocals", "drums", "bass", "guitar", "piano", "other")
CHILDREN_OF = {VOCALS: STEMS_FROM_VOCALS, DRUMS: STEMS_FROM_DRUMS}
# Ficha del catálogo de instrumentos (F3) que dibuja el ícono de cada pista, con su familia.
TRACK_INSTRUMENTS = {
    "vocals": ("soprano", "voice"), "lead_vocals": ("soprano", "voice"), "backing_vocals": ("choir", "voice"),
    "drums": ("drum-kit", "percussion"), "bass": ("bass-4-string", "fretted"), "guitar": ("guitar", "fretted"),
    "piano": ("piano", "keyboard"), "other": ("staff", "generic"),
}
# Instrumentos del catálogo que son "la pista misma": elegirlos no avisa que suenan dentro de otra.
NATIVE_INSTRUMENTS = {
    "guitar": frozenset({"guitar", "guitar-7-string", "guitar-12-string"}),
    "bass": frozenset({"bass-4-string", "bass-5-string", "bass-6-string", "fretless-bass", "double-bass"}),
    "piano": frozenset({"piano"}),
    "drums": frozenset({"drum-kit"}),
    "backing_vocals": frozenset({"choir"}),
}
# Familias cuya voz suena en la pista de voces (principal si está separada).
VOICE_FAMILY = "voice"
# Cantidad de pistas que eligen las teclas 1 a 6 en el panel de Yo toco.
NUMBERED_PART_KEYS = 6


@dataclass(frozen=True)
class TrackNode:
    """Una pista del panel: su id (el nombre del stem), si tiene notas transcriptas y sus hijas."""

    id: str
    has_notes: bool = False
    children: tuple["TrackNode", ...] = ()
    parent: str | None = None

    def ids(self) -> tuple[str, ...]:
        return (self.id, *(child.id for child in self.children))


@dataclass(frozen=True)
class CatalogInstrument:
    """Lo que el panel de Yo toco necesita de una ficha del catálogo: id, nombre visible y familia."""

    id: str
    name: str
    family: str


@dataclass(frozen=True)
class PartChoice:
    """Lo que pasa al elegir un instrumento en Yo toco: qué pista se apaga y, si no es la suya, dentro de cuál suena."""

    track: str | None
    instrument: str | None = None
    sounds_inside: str | None = None


def build_track_tree(manifest: StemsManifest | None, parts_with_notes: frozenset[str] = frozenset()) -> tuple[TrackNode, ...]:
    """Pistas de la obra en el orden del panel; vacío si la obra no se separó. Una pista madre lleva como hijas las
    piezas que el manifiesto trae (Batería en sus 6 piezas, Voces en principal y coros)."""
    if manifest is None:
        return ()
    present = {stem.name for stem in manifest.stems}
    tree = []
    for name in TOP_LEVEL_ORDER:
        if name not in present:
            continue
        children = tuple(TrackNode(child, child in parts_with_notes, parent=name)
                         for child in CHILDREN_OF.get(name, ()) if child in present)
        has_notes = name in parts_with_notes or any(child.has_notes for child in children)
        tree.append(TrackNode(name, has_notes, children))
    return tuple(tree)


def has_mixer(tree: tuple[TrackNode, ...]) -> bool:
    """Hay mezclador y Yo toco solo con más de una pista: en una obra Piano solo no hay nada que apagar."""
    return len(tree) > 1


def selectable_parts(tree: tuple[TrackNode, ...]) -> tuple[str, ...]:
    """Pistas que se eligen como "mi parte": Voces se elige por principal o coros si están separadas; Batería entera."""
    parts = []
    for node in tree:
        if node.id == VOCALS and node.children:
            parts.extend(child.id for child in node.children)
        else:
            parts.append(node.id)
    return tuple(parts)


def numbered_part(tree: tuple[TrackNode, ...], number: int) -> str | None:
    """La pista que elige la tecla `number` (1 a 6) en Yo toco; None si no hay tantas."""
    parts = selectable_parts(tree)
    if 1 <= number <= min(NUMBERED_PART_KEYS, len(parts)):
        return parts[number - 1]
    return None


def find_node(tree: tuple[TrackNode, ...], track: str) -> TrackNode | None:
    """La pista `track` del árbol, madre o hija; None si la obra no la tiene."""
    return next((node for parent in tree for node in (parent, *parent.children) if node.id == track), None)


def track_ids(tree: tuple[TrackNode, ...]) -> frozenset[str]:
    """Ids de todas las pistas del árbol, madres e hijas."""
    return frozenset(track for node in tree for track in node.ids())


def choose_instrument(instrument: CatalogInstrument, tree: tuple[TrackNode, ...]) -> PartChoice:
    """Elegir un instrumento del catálogo en Yo toco. Suena en su unidad curada si existe, en la pista a la que
    pertenece si la obra la tiene (una voz solista en la principal) y si no, dentro de Otros, con el aviso.
    Sin ninguna de esas pistas no hay qué apagar (`track` None)."""
    present = track_ids(tree)
    if instrument.id in present:
        return PartChoice(instrument.id, instrument.id)
    for track, natives in NATIVE_INSTRUMENTS.items():
        if instrument.id in natives and track in present:
            return PartChoice(track, instrument.id)
    if instrument.family == VOICE_FAMILY:
        lead = next((track for track in ("lead_vocals", VOCALS) if track in present), None)
        if lead is not None:
            return PartChoice(lead, instrument.id, None if instrument.id not in NATIVE_INSTRUMENTS["backing_vocals"]
                              else lead)
    if OTHER in present:
        return PartChoice(OTHER, instrument.id, OTHER)
    return PartChoice(None, instrument.id)


def normalized(text: str) -> str:
    """Minúsculas sin tildes: "violin" encuentra "Violín"."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(character for character in decomposed if not unicodedata.combining(character))


def search_instruments(instruments: tuple[CatalogInstrument, ...], query: str) -> tuple[CatalogInstrument, ...]:
    """Instrumentos cuyo nombre o id contiene cada palabra de la búsqueda, sin importar mayúsculas ni tildes."""
    words = normalized(query).split()
    if not words:
        return ()
    return tuple(instrument for instrument in instruments
                 if all(word in normalized(instrument.name) or word in instrument.id for word in words))


def family_counts(instruments: tuple[CatalogInstrument, ...], families: tuple[str, ...]) -> dict[str, int]:
    """Cuántos instrumentos tiene cada familia, en el orden dado."""
    counts = {family: 0 for family in families}
    for instrument in instruments:
        if instrument.family in counts:
            counts[instrument.family] += 1
    return counts


def track_settings(state: MixState, track: str) -> TrackSettings:
    return state.tracks.get(track, TrackSettings())


def is_inherited_mute(state: MixState, node: TrackNode) -> bool:
    """Una hija calla porque su madre está en M (silenciar la madre silencia las hijas)."""
    return node.parent is not None and track_settings(state, node.parent).is_muted


def active_preset(state: MixState) -> MixPreset | None:
    """El atajo que describe el estado actual, o None si el usuario lo cambió a mano después."""
    soloed = {name for name, settings in state.tracks.items() if settings.is_soloed}
    is_any_muted = any(settings.is_muted for settings in state.tracks.values())
    is_any_lowered = any(settings.volume_percent != TrackSettings().volume_percent for settings in state.tracks.values())
    part = state.your_part.track
    if state.is_your_part_enabled:
        return MixPreset.WITHOUT_MY_PART if part is not None and not soloed else None
    if part is not None and soloed == {part}:
        return MixPreset.ONLY_MY_PART
    if not soloed and not is_any_muted and not is_any_lowered:
        return MixPreset.ALL
    return None
