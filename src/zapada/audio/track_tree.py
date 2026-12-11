"""Árbol de pistas del mezclador y reglas de Yo toco, sin Qt.

`build_track_tree` es el único lugar que arma las pistas de una obra a partir de `stems.json`: Batería con sus
piezas, Voces con principal y coros, el resto de las pistas de la mezcla y, dentro de Otros, las unidades curadas de
`curation.json` (instrumentos aislados de `other`, con sus familias). Las pistas de la mezcla que la curación mandó a
Descartadas no son filas (siguen sonando en la mezcla) y la percusión orquestal es una pista sola, sin piezas. Lo
demás son reglas puras que usan el panel Pistas y el de Yo toco.
"""
from __future__ import annotations

import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, replace

from zapada.audio.mix_state import MixPreset, MixState, TrackSettings
from zapada.separation.curated_tracks import CuratedTracks, CuratedUnit
from zapada.separation.stems import OTHERS_STEM, STEM_CHILDREN, STEMS_FROM_MIX, StemsManifest
from zapada.transcription.section_split import LINE_SEPARATOR

VOCALS = "vocals"
OTHER = OTHERS_STEM
# Order of the top-level tracks in the panel (the approved mockup's): vocals and drums first, then the rest of the
# stems of the mix.
TOP_LEVEL_ORDER = (VOCALS, "drums", *(stem for stem in STEMS_FROM_MIX if stem not in (VOCALS, "drums")))
CHILDREN_OF = STEM_CHILDREN
# Ficha del catálogo de instrumentos (F3) que dibuja el ícono de cada pista, con su familia.
TRACK_INSTRUMENTS = {
    "vocals": ("soprano", "voice"), "lead_vocals": ("soprano", "voice"), "backing_vocals": ("choir", "voice"),
    "drums": ("drum-kit", "percussion"), "bass": ("bass-4-string", "fretted"), "guitar": ("guitar", "fretted"),
    "piano": ("piano", "keyboard"), "other": ("staff", "generic"), "percussion": ("timpani", "percussion"),
}
# The drums track when the curation took it for orchestral percussion: same id in the mixer, other name and icon.
PERCUSSION = "percussion"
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
    """Una pista del panel: su id (el nombre del stem, o la clave de una unidad curada como "other/saxophone"), si
    tiene notas transcriptas, sus hijas, su madre y todas sus madres (de la más cercana a la de primer nivel). Una
    unidad curada lleva `unit`; una línea de una sección (Coro 1), su número en `line` y su madre es la sección."""

    id: str
    has_notes: bool = False
    children: tuple[TrackNode, ...] = ()
    parent: str | None = None
    ancestors: tuple[str, ...] = ()
    unit: CuratedUnit | None = None
    line: int = 0
    section_unit: CuratedUnit | None = None
    is_percussion: bool = False

    def __post_init__(self) -> None:
        if self.parent is not None and not self.ancestors:
            object.__setattr__(self, "ancestors", (self.parent,))

    def nodes(self) -> Iterator[TrackNode]:
        """La pista y todas sus descendientes, cada madre antes que sus hijas."""
        yield self
        for child in self.children:
            yield from child.nodes()

    def ids(self) -> tuple[str, ...]:
        return tuple(node.id for node in self.nodes())

    def depth(self) -> int:
        return len(self.ancestors)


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


def build_track_tree(manifest: StemsManifest | None, parts_with_notes: frozenset[str] = frozenset(),
                     curated: CuratedTracks | None = None,
                     lines: dict[str, str] | None = None) -> tuple[TrackNode, ...]:
    """Pistas de la obra en el orden del panel; vacío si la obra no se separó. Una pista madre lleva como hijas las
    piezas que el manifiesto trae (Batería en sus 6 piezas, Voces en principal y coros) y Otros las unidades curadas
    (una familia curada, como Vientos, con sus instrumentos). Una sección partida en líneas (`lines`, línea a
    sección, en orden) las lleva como hijas, como las piezas de la batería."""
    tree = _bare_tree(manifest, parts_with_notes, curated)
    return tuple(_with_lines(node, lines or {}, parts_with_notes) for node in tree)


def _with_lines(node: TrackNode, lines: dict[str, str], parts_with_notes: frozenset[str]) -> TrackNode:
    children = tuple(_with_lines(child, lines, parts_with_notes) for child in node.children)
    ancestors = (node.id, *node.ancestors)
    numbered = sorted((int(line.rsplit(LINE_SEPARATOR, 1)[1]), line) for line, section in lines.items()
                      if section == node.id)
    children += tuple(TrackNode(line, line in parts_with_notes, (), node.id, ancestors, None, number, node.unit)
                      for number, line in numbered)
    return replace(node, children=children)


def _bare_tree(manifest: StemsManifest | None, parts_with_notes: frozenset[str],
               curated: CuratedTracks | None) -> tuple[TrackNode, ...]:
    if manifest is None:
        return ()
    present = {stem.name for stem in manifest.stems}
    is_percussion = curated is not None and curated.is_percussion
    tree = []
    for name in TOP_LEVEL_ORDER:
        if name not in present or (curated is not None and not curated.is_stem_kept(name)):
            continue
        if name == OTHER and curated is not None:
            children = tuple(_unit_node(unit, (OTHER,), parts_with_notes) for unit in curated.units)
        elif name == "drums" and is_percussion:
            children = ()
        else:
            children = tuple(TrackNode(child, child in parts_with_notes, parent=name)
                             for child in CHILDREN_OF.get(name, ()) if child in present)
        has_notes = name in parts_with_notes or any(child.has_notes for child in children)
        tree.append(TrackNode(name, has_notes, children, is_percussion=name == "drums" and is_percussion))
    return tuple(tree)


def _unit_node(unit: CuratedUnit, ancestors: tuple[str, ...], parts_with_notes: frozenset[str]) -> TrackNode:
    children = tuple(_unit_node(child, (unit.key, *ancestors), parts_with_notes) for child in unit.children)
    return TrackNode(unit.key, unit.key in parts_with_notes, children, ancestors[0], ancestors, unit)


def walk(tree: tuple[TrackNode, ...]) -> Iterator[TrackNode]:
    """Todas las pistas del árbol, cada madre antes que sus hijas."""
    for node in tree:
        yield from node.nodes()


# Yo toco needs something left to play over: at least this many tracks the curation kept (in any mode).
MIN_PLAY_ALONG_TRACKS = 2


def has_mixer(tree: tuple[TrackNode, ...], curated: CuratedTracks | None = None) -> bool:
    """There is a mixer (the Tracks panel) with more than one track, or in a separated work whose curation left one
    or none: the panel is where its discarded tracks are recovered and the sensitivity changes. A work without
    separated tracks has a single track, the whole recording."""
    return len(tree) > 1 or (curated is not None and curated.stems is not None)


def can_play_along(tree: tuple[TrackNode, ...]) -> bool:
    """Yo toco only with at least MIN_PLAY_ALONG_TRACKS kept tracks: with a single one (a piano solo where everything
    else went to Discarded) muting your part leaves nothing to play over."""
    return len(tree) >= MIN_PLAY_ALONG_TRACKS


def selectable_parts(tree: tuple[TrackNode, ...]) -> tuple[str, ...]:
    """Pistas que se eligen como "mi parte": Voces se elige por principal o coros si están separadas; Batería entera;
    Otros y, después, cada unidad curada (una familia y sus instrumentos); cada línea de una sección después de ella."""
    parts = []
    for node in tree:
        if node.id == VOCALS and node.children and not node.children[0].line:
            parts.extend(child_id for child in node.children for child_id in child.ids())
        elif node.id == OTHER:
            parts.extend(node.ids())
        else:
            parts.append(node.id)
            parts.extend(child.id for child in node.children if child.line)
    return tuple(parts)


def find_node(tree: tuple[TrackNode, ...], track: str) -> TrackNode | None:
    """La pista `track` del árbol, madre o hija; None si la obra no la tiene."""
    return next((node for node in walk(tree) if node.id == track), None)


def track_ids(tree: tuple[TrackNode, ...]) -> frozenset[str]:
    """Ids de todas las pistas del árbol, madres e hijas."""
    return frozenset(node.id for node in walk(tree))


def part_choice(node: TrackNode) -> PartChoice:
    """Elegir una pista como mi parte: una unidad curada lleva el instrumento sugerido por su cabeza."""
    return PartChoice(node.id, node.unit.instrument if node.unit is not None else None)


def choose_instrument(instrument: CatalogInstrument, tree: tuple[TrackNode, ...]) -> PartChoice:
    """Elegir un instrumento del catálogo en Yo toco. Suena en su unidad curada si existe, en la pista a la que
    pertenece si la obra la tiene (una voz solista en la principal) y si no, dentro de Otros, con el aviso.
    Sin ninguna de esas pistas no hay qué apagar (`track` None)."""
    present = track_ids(tree)
    if instrument.id in present:
        return PartChoice(instrument.id, instrument.id)
    unit = next((node for node in walk(tree) if node.unit is not None and instrument.id in node.unit.instruments),
                None)
    if unit is not None:
        return PartChoice(unit.id, instrument.id)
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
    """Una hija calla porque su madre (o una madre de su madre) está en M: silenciar la madre silencia las hijas."""
    return any(track_settings(state, ancestor).is_muted for ancestor in node.ancestors)


def audible_tracks(tree: tuple[TrackNode, ...], gains: dict[str, float],
                   meter_gains: dict[str, float]) -> frozenset[str]:
    """Las pistas que hoy se oyen, para atenuar los carriles que no. No repite las reglas de la mezcla: sale de las
    ganancias que ella calcula (`mix_state.source_gains` y `meter_gains`). Una pista suena si suena su archivo, el de
    una hija o el de una madre (una madre suena por sus hijas y las hijas con ella); una unidad curada, si suena
    con su familia (`meter_gains`)."""
    def level(node: TrackNode) -> float:
        return meter_gains.get(node.id, 0.0) if node.unit is not None else gains.get(node.id, 0.0)

    audible = set()
    for node in walk(tree):
        if node.unit is not None:
            related = (node,)
        else:
            related = (node, *walk(node.children), *(find_node(tree, ancestor) for ancestor in node.ancestors))
        if any(related_node is not None and level(related_node) > 0 for related_node in related):
            audible.add(node.id)
    return frozenset(audible)


def active_preset(state: MixState) -> MixPreset | None:
    """El atajo que describe el estado actual, o None si el usuario lo cambió a mano después."""
    soloed = {name for name, settings in state.tracks.items() if settings.is_soloed}
    is_any_muted = any(settings.is_muted for settings in state.tracks.values())
    is_any_lowered = any(settings.volume_percent != TrackSettings().volume_percent
                         for settings in state.tracks.values())
    part = state.your_part.track
    if state.is_your_part_enabled:
        return MixPreset.WITHOUT_MY_PART if part is not None and not soloed else None
    if part is not None and soloed == {part}:
        return MixPreset.ONLY_MY_PART
    if not soloed and not is_any_muted and not is_any_lowered:
        return MixPreset.ALL
    return None
