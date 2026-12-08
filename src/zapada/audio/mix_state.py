"""Estado del mezclador de una obra (clave `mix` de obra.json): volúmenes, M, S, familias expandidas,
Yo toco y su modo y nivel de guía. Contrato en docs/formats.md. Acá vive también la regla de qué suena: la ganancia de
cada archivo de pista (las separadas y las unidades curadas de Otros), los presets y cuándo vale el audio original.
Sin Qt.

Un valor fuera de rango o un modo desconocido es un error explícito: no se corrige en silencio."""
from __future__ import annotations

import copy
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

from zapada.audio.equalizer import FLAT_EQ, EqChain, EqSettings, eq_payload, non_flat, read_eq_payload
from zapada.errors import CodedError
from zapada.separation.stems import OTHERS_STEM, present_children
from zapada.works.work import WorkPaths

MIX_VERSION = 1
DEFAULT_GUIDE_PERCENT = 20
MIN_GUIDE_PERCENT = 5
MAX_GUIDE_PERCENT = 50
FULL_VOLUME_PERCENT = 100
# Decimales del volumen de una pista: el fader del mezclador baja hasta -60 dB sin saltos entre 0 y 1 %.
VOLUME_DECIMALS = 4
# Panorama de una pista: de -100 (todo a la izquierda) a 100 (todo a la derecha); 0 es el centro.
MAX_PAN_PERCENT = 100
# Diferencia de ganancia por debajo de la cual una fuente curada no suma nada.
GAIN_EPSILON = 1e-9
# Una fuente curada con panorama distinto del de su base suena como dos términos sobre el mismo archivo: el suyo y el
# de su base restado, con la clave de la fuente más este sufijo (`base_term`).
BASE_TERM_SUFFIX = "#base"
# El audio MIDI de una parte (zapada.audio.part_audio) es otra fuente del mezclador: la clave de su pista más este sufijo
# (`part_term`).
PART_TERM_SUFFIX = "#midi"
# Deshacer del mezclador (TRK-04): cuántos cambios guarda la sesión, y en cuánto tiempo los pasos seguidos de un mismo
# deslizador (el volumen de una pista, el nivel de la guía) cuentan como un solo cambio.
MIX_HISTORY_LIMIT = 100
MIX_HISTORY_MERGE_SECONDS = 1.0


class PartMode(StrEnum):
    """Cómo suena la parte del músico con Yo toco prendido: Silenciada o Guía a `guide_percent` (el valor es el que se
    guarda en obra.json)."""

    MUTED = "silenced"
    GUIDE = "guide"


class MixPreset(StrEnum):
    """Los 3 atajos del mezclador (decisión 1 del plan): Todo vuelve al original y apaga Yo toco, Sin mi parte prende
    Yo toco con el modo guardado, Solo mi parte deja sonar solo la parte sin prender el switch. No se guardan."""

    ALL = "all"
    WITHOUT_MY_PART = "without_my_part"
    ONLY_MY_PART = "only_my_part"


@dataclass
class TrackSettings:
    volume_percent: int | float = FULL_VOLUME_PERCENT
    is_muted: bool = False
    is_soloed: bool = False
    pan_percent: int = 0
    eq: EqSettings = FLAT_EQ

    def is_default(self) -> bool:
        return self == TrackSettings()


@dataclass
class YourPart:
    """Yo toco: la pista del músico, cómo suena (Silenciada o Guía) y el nivel de la guía. `instrument` es el
    instrumento del catálogo que eligió si no tiene pista propia (un saxo suena dentro de `other`); None si eligió
    la pista misma."""

    track: str | None = None
    mode: PartMode = PartMode.MUTED
    guide_percent: int = DEFAULT_GUIDE_PERCENT
    instrument: str | None = None


@dataclass
class MixState:
    tracks: dict[str, TrackSettings] = field(default_factory=dict)
    expanded: list[str] = field(default_factory=list)
    your_part: YourPart = field(default_factory=YourPart)
    is_your_part_enabled: bool = False

    def settings(self, name: str) -> TrackSettings:
        return self.tracks.get(name, TrackSettings())

    def copy(self) -> MixState:
        return copy.deepcopy(self)

    @staticmethod
    def _eq_payload(settings: TrackSettings) -> dict:
        """El ecualizador de una pista solo se guarda si no es plano: las obras anteriores no lo tienen."""
        return {} if settings.eq == FLAT_EQ else {"eq": eq_payload(settings.eq)}

    def to_payload(self) -> dict:
        return {
            "version": MIX_VERSION,
            "tracks": {name: {"volume": settings.volume_percent, "muted": settings.is_muted, "soloed": settings.is_soloed,
                                     "pan": settings.pan_percent, **self._eq_payload(settings)}
                       for name, settings in self.tracks.items()},
            "expanded": list(self.expanded),
            "your_part": {"enabled": self.is_your_part_enabled, "track": self.your_part.track,
                          "mode": self.your_part.mode.value, "guide_percent": self.your_part.guide_percent,
                          "instrument": self.your_part.instrument},
        }


def _checked_percent(value: object, low: int, high: int, field_name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise CodedError("mix-state-invalid", f"{field_name}={value!r} fuera de {low} a {high}")
    return value


def _checked_volume(value: object, field_name: str) -> int | float:
    """El volumen de una pista: entero (versiones anteriores) o decimal, de 0 a 100."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= FULL_VOLUME_PERCENT:
        raise CodedError("mix-state-invalid", f"{field_name}={value!r} fuera de 0 a {FULL_VOLUME_PERCENT}")
    return value


def read_mix_state(document: dict) -> MixState:
    """El estado guardado en obra.json; sin la clave `mix` (obras anteriores) vale el estado por omisión."""
    raw = document.get("mix")
    if raw is None:
        return MixState()
    if not isinstance(raw, dict) or raw.get("version") != MIX_VERSION:
        raise CodedError("mix-state-invalid", "versión o forma del bloque mix")
    tracks = {}
    for name, value in dict(raw.get("tracks", {})).items():
        tracks[str(name)] = TrackSettings(
            volume_percent=_checked_volume(value.get("volume", FULL_VOLUME_PERCENT), f"tracks.{name}.volume"),
            is_muted=bool(value.get("muted", False)), is_soloed=bool(value.get("soloed", False)),
            pan_percent=_checked_percent(value.get("pan", 0), -MAX_PAN_PERCENT, MAX_PAN_PERCENT, f"tracks.{name}.pan"),
            eq=read_eq_payload(value["eq"], f"tracks.{name}.eq") if "eq" in value else FLAT_EQ)
    part = raw.get("your_part", {})
    try:
        mode = PartMode(part.get("mode", PartMode.MUTED.value))
    except ValueError as error:
        raise CodedError("mix-state-invalid", f"modo de Yo toco desconocido: {part.get('mode')!r}") from error
    instrument = part.get("instrument")
    if instrument is not None and not isinstance(instrument, str):
        raise CodedError("mix-state-invalid", f"instrumento de Yo toco: {instrument!r}")
    your_part = YourPart(track=part.get("track"), mode=mode,
                         guide_percent=_checked_percent(part.get("guide_percent", DEFAULT_GUIDE_PERCENT),
                                                        MIN_GUIDE_PERCENT, MAX_GUIDE_PERCENT, "your_part.guide_percent"),
                         instrument=instrument)
    return MixState(tracks=tracks, expanded=[str(name) for name in raw.get("expanded", [])], your_part=your_part,
                    is_your_part_enabled=bool(part.get("enabled", False)))


def sound_of(state: MixState) -> tuple:
    """Lo que deshacer devuelve: M, S, volumen y panorama de cada pista y Yo toco (switch, parte, modo y nivel de la guía). Las
    familias abiertas son de la vista y no cuentan."""
    tracks = {name: (settings.volume_percent, settings.is_muted, settings.is_soloed, settings.pan_percent, settings.eq)
              for name, settings in state.tracks.items() if not settings.is_default()}
    part = state.your_part
    return (tracks, state.is_your_part_enabled, part.track, part.mode, part.guide_percent, part.instrument)


def with_sound_of(state: MixState, source: MixState) -> MixState:
    """`state` con M, S, volúmenes y Yo toco de `source`."""
    result = state.copy()
    result.tracks = copy.deepcopy(source.tracks)
    result.your_part = copy.deepcopy(source.your_part)
    result.is_your_part_enabled = source.is_your_part_enabled
    return result


# Los deslizadores cuyos pasos seguidos se juntan en uno de la historia: el volumen de cada pista y el nivel de la guía.
GUIDE_SLIDER = "guide"


def pan_slider(track_id: str) -> str:
    """El deslizador del panorama de una pista, para juntar sus pasos seguidos en un solo cambio de la historia."""
    return f"pan:{track_id}"


def eq_slider(track_id: str, band: str) -> str:
    """La perilla de una banda del ecualizador de una pista, para juntar sus pasos seguidos en un solo cambio."""
    return f"eq:{track_id}:{band}"


def volume_slider(track_id: str) -> str:
    return f"volume:{track_id}"


class MixHistory:
    """Deshacer y rehacer del mezclador en la sesión (no se guarda en obra.json). Cada cambio que mueve M, S, un volumen
    o Yo toco es un paso; los pasos seguidos del mismo deslizador en menos de MIX_HISTORY_MERGE_SECONDS se juntan en
    uno (arrastrar el volumen se deshace de una vez). Guarda los últimos MIX_HISTORY_LIMIT."""

    def __init__(self, limit: int = MIX_HISTORY_LIMIT, merge_seconds: float = MIX_HISTORY_MERGE_SECONDS,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.limit = limit
        self.merge_seconds = merge_seconds
        self.clock = clock
        self._undo: list[MixState] = []
        self._redo: list[MixState] = []
        self._last_key = ""
        self._last_at = 0.0

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def clear(self) -> None:
        self._undo.clear()
        self._redo.clear()
        self._last_key = ""

    def record(self, before: MixState, after: MixState, slider: str = "") -> bool:
        """Anota un cambio del usuario. `slider` nombra el deslizador que lo hizo (volume_slider, GUIDE_SLIDER); vacío
        para un M, un S, un atajo o la parte, que siempre abren un paso. Devuelve True si abrió un paso nuevo (False si
        no cambió el sonido o se juntó con el paso anterior del mismo deslizador)."""
        if sound_of(before) == sound_of(after):
            return False
        now = self.clock()
        self._redo.clear()
        is_merged = (bool(slider) and slider == self._last_key and now - self._last_at < self.merge_seconds
                     and bool(self._undo))
        self._last_key, self._last_at = slider, now
        if is_merged:
            return False
        self._undo.append(before.copy())
        del self._undo[:-self.limit]
        return True

    def undo(self, current: MixState) -> MixState | None:
        """El estado de antes del último paso (con las familias abiertas de `current`), o None si no hay pasos."""
        if not self._undo:
            return None
        step = self._undo.pop()
        self._redo.append(current.copy())
        self._last_key = ""
        return with_sound_of(current, step)

    def redo(self, current: MixState) -> MixState | None:
        """El estado que deshizo el último deshacer, o None si no hay nada para rehacer."""
        if not self._redo:
            return None
        step = self._redo.pop()
        self._undo.append(current.copy())
        self._last_key = ""
        return with_sound_of(current, step)


def save_mix_state(paths: WorkPaths, state: MixState) -> None:
    """Escribe la clave `mix` en obra.json (a un temporal que se renombra); conserva el resto del documento."""
    if not paths.work_file.is_file():
        raise CodedError("work-file-missing", path=str(paths.work_file))
    document = json.loads(paths.work_file.read_text(encoding="utf-8"))
    document["mix"] = state.to_payload()
    temporary = paths.work_file.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(paths.work_file)


def load_mix_state(paths: WorkPaths) -> MixState:
    if not paths.work_file.is_file():
        return MixState()
    return read_mix_state(json.loads(paths.work_file.read_text(encoding="utf-8")))


def apply_preset(state: MixState, preset: MixPreset) -> MixState:
    """Estado que deja cada preset: los 3 vuelven M, S y volúmenes a su valor por omisión. "Todo" apaga Yo toco (suena
    el original), "Sin mi parte" lo prende con el modo guardado y "Solo mi parte" deja sonar solo la parte (un solo S)
    sin prender Yo toco. Sin parte elegida, "Sin mi parte" y "Solo mi parte" dejan todo sonando."""
    result = state.copy()
    result.tracks = {}
    result.is_your_part_enabled = preset == MixPreset.WITHOUT_MY_PART
    if preset == MixPreset.ONLY_MY_PART and state.your_part.track is not None:
        result.tracks[state.your_part.track] = TrackSettings(is_soloed=True)
    return result


@dataclass(frozen=True)
class CuratedMix:
    """Lo que el mezclador necesita de la curación de Otros (zapada.separation.curated_tracks): la madre de cada unidad (`other` o
    la familia curada que la contiene), la pista SW de cada cabeza plegada. Las unidades suenan por diferencia con su madre (docs/formats.md)."""

    parents: dict[str, str] = field(default_factory=dict)
    folds: dict[str, str] = field(default_factory=dict)
    # Las líneas de una sección (Coro 1, Trompeta 2) y su sección; las que no son limpias (docs/formats.md).
    lines: dict[str, str] = field(default_factory=dict)
    dirty_lines: frozenset[str] = frozenset()

    def chain(self, unit: str) -> list[str]:
        """La unidad y sus madres hasta Otros incluida."""
        chain = [unit]
        while chain[-1] in self.parents:
            chain.append(self.parents[chain[-1]])
        return chain


NO_CURATION = CuratedMix()


def _part_factor(state: MixState, name: str, curated: CuratedMix = NO_CURATION) -> float:
    """Lo que Yo toco le hace a la pista elegida: callarla o dejarla de guía a su nivel. Una línea que no es limpia
    no se puede sacar sola: Yo toco se lo hace a su sección entera (y la línea no suma nada propio)."""
    if not state.is_your_part_enabled or state.your_part.track is None:
        return 1.0
    track = state.your_part.track
    if track in curated.dirty_lines:
        track = curated.lines.get(track, track)
    if track != name:
        return 1.0
    return 0.0 if state.your_part.mode == PartMode.MUTED else state.your_part.guide_percent / 100.0


class _MixRules:
    """M, S, volumen y Yo toco de cada pista, con las reglas de madres e hijas: una sola regla para todas las madres,
    también las familias curadas (Vientos), cuyas hijas siempre tienen sus propios valores."""

    def __init__(self, state: MixState, stem_names, curated: CuratedMix) -> None:
        self.state = state
        self.curated = curated
        self.stem_names = tuple(stem_names)
        self.units = tuple(unit for unit in curated.parents if OTHERS_STEM in self.stem_names)
        self.parent_of = {child: parent for parent, children in present_children(self.stem_names).items()
                          for child in children}
        self.lines = tuple(line for line, section in curated.lines.items()
                           if section in self.stem_names or section in self.units)
        self.any_solo = any(self.settings(name).is_soloed for name in (*self.stem_names, *self.units, *self.lines))

    def settings(self, name: str) -> TrackSettings:
        return self.state.settings(name)

    def level(self, name: str) -> float:
        return self.settings(name).volume_percent / 100.0 * _part_factor(self.state, name, self.curated)

    def chain(self, name: str) -> list[str]:
        """La pista y las que la contienen: una línea, su sección y las madres de la sección."""
        if name in self.curated.lines:
            return [name, *self.chain(self.curated.lines[name])]
        if name in self.curated.parents:
            return self.curated.chain(name)
        if name in self.parent_of:
            return [name, self.parent_of[name]]
        return [name]

    def heard_gain(self, name: str) -> float:
        """Ganancia con que se oye una pista: su volumen por el de cada pista que la contiene, si todas suenan."""
        chain = self.chain(name)
        if not self.is_audible(*chain):
            return 0.0
        gain = 1.0
        for member in chain:
            gain *= self.level(member)
        return gain

    def is_audible(self, name: str, *related: str) -> bool:
        if any(self.settings(other).is_muted for other in (name, *related)):
            return False
        return not self.any_solo or any(self.settings(other).is_soloed for other in (name, *related))

    def unit_gain(self, unit: str) -> float:
        """Ganancia con que se oye una unidad curada: su volumen por el de cada madre, si ella y sus madres suenan."""
        chain = self.curated.chain(unit)
        if not self.is_audible(*chain):
            return 0.0
        gain = 1.0
        for name in chain:
            gain *= self.level(name)
        return gain

    def own_gain(self, name: str) -> float:
        """Ganancia de una pista separada por sí misma (sin mirar si suena por sus hijas)."""
        return self.level(name) if self.is_audible(name) else 0.0


def base_term(source: str) -> str:
    """Clave del término que resta la base de una fuente curada (ganancia negativa y panorama de la base)."""
    return source + BASE_TERM_SUFFIX


def source_gains(state: MixState, stem_names: list[str] | tuple[str, ...],
                 curated: CuratedMix = NO_CURATION) -> dict[str, float]:
    """Ganancia de cada archivo de pista en la mezcla.

    M calla la pista; si hay algún S, solo suenan las pistas con S (una hija suena si ella o su madre lo tiene). Una
    madre (voces, batería) suena con su propio archivo mientras todas sus hijas siguen en su valor por omisión; si
    alguna hija cambia (o es la parte de Yo toco), suenan las hijas con el volumen de la madre multiplicado y la madre
    calla. Silenciar la madre calla a las hijas.

    Las unidades curadas de Otros suman su archivo con la diferencia entre su ganancia y la de su madre (puede ser
    negativa: silenciar el saxo lo resta de Otros); una cabeza plegada suma la diferencia entre la pista SW donde se
    pliega y Otros. Con todo en su valor esas diferencias son 0. Si la fuente tiene un panorama distinto del de su
    base, la diferencia no alcanza (el panorama de la unidad tiene que sonar aunque baje su ganancia): suma su ganancia
    propia y su base se resta aparte, en `base_term`."""
    rules = _MixRules(state, stem_names, curated)
    children_of = present_children(stem_names)
    parent_of = {child: parent for parent, children in children_of.items() for child in children}
    gains: dict[str, float] = {}
    for name in stem_names:
        if name in parent_of:
            continue
        children = children_of.get(name, [])
        uses_children = any(not state.settings(child).is_default() or _part_factor(state, child, curated) != 1.0
                            for child in children)
        gains[name] = 0.0 if uses_children or not rules.is_audible(name) else rules.level(name)
        for child in children:
            gains[child] = rules.level(name) * rules.level(child) if uses_children and rules.is_audible(child, name) \
                else 0.0
    terms = _curated_terms(rules, gains, _effective_pans(rules, stem_names, curated),
                           _effective_eqs(rules, stem_names, curated))
    for name, term in terms.items():
        if not term.is_split():
            gains[name] = _difference(term.gain, term.base_gain)
        else:
            gains[name] = term.gain
            gains[base_term(name)] = -term.base_gain
    return gains


def _line_terms(rules: _MixRules, pans: dict[str, float], eqs: dict[str, EqChain]) -> dict[str, _CuratedTerm]:
    """Cada línea de una sección con la ganancia con que se oye y la de su sección: su audio suma la diferencia."""
    return {line: _CuratedTerm(rules.heard_gain(line), rules.heard_gain(rules.curated.lines[line]), pans[line],
                               pans[rules.curated.lines[line]], eqs[line], eqs[rules.curated.lines[line]])
            for line in rules.lines}


def _clamped_pan(percent: int) -> float:
    return max(-MAX_PAN_PERCENT, min(MAX_PAN_PERCENT, percent)) / MAX_PAN_PERCENT


@dataclass(frozen=True)
class _CuratedTerm:
    """Lo que una fuente curada suma sobre su base: su ganancia y panorama menos los de la base."""

    gain: float
    base_gain: float
    pan: float
    base_pan: float
    eq: EqChain = ()
    base_eq: EqChain = ()

    def is_split(self) -> bool:
        """Su panorama o su ecualizador difieren de los de su base: no alcanza la diferencia de ganancias."""
        return self.pan != self.base_pan or self.eq != self.base_eq


def _effective_pans(rules: _MixRules, stem_names: list[str] | tuple[str, ...],
                    curated: CuratedMix) -> dict[str, float]:
    """Panorama con que suena cada pista y cada fuente curada: una hija o una unidad suma el suyo al de su madre."""
    parent_of = {child: parent for parent, children in present_children(stem_names).items() for child in children}
    pans: dict[str, float] = {}
    for name in stem_names:
        parent = parent_of.get(name)
        pans[name] = _clamped_pan(rules.settings(name).pan_percent + (rules.settings(parent).pan_percent
                                                                       if parent else 0))
    if OTHERS_STEM in stem_names:
        _add_unit_pans(rules, curated, pans)
    for line in rules.lines:
        section = curated.lines[line]
        pans[line] = max(-1.0, min(1.0, pans[section] + _clamped_pan(rules.settings(line).pan_percent)))
    return pans


def _effective_eqs(rules: _MixRules, stem_names: list[str] | tuple[str, ...],
                   curated: CuratedMix) -> dict[str, EqChain]:
    """Ecualizador con que suena cada pista y cada fuente curada: la cadena de su madre y después la suya."""
    parent_of = {child: parent for parent, children in present_children(stem_names).items() for child in children}
    eqs: dict[str, EqChain] = {}
    for name in stem_names:
        parent = parent_of.get(name)
        eqs[name] = non_flat(*((rules.settings(parent).eq,) if parent else ()), rules.settings(name).eq)
    if OTHERS_STEM in stem_names:
        for unit in rules.units:
            _unit_eq(rules, curated, eqs, unit)
        for head, target in curated.folds.items():
            if target in rules.stem_names:
                eqs[head] = eqs[target]
    for line in rules.lines:
        eqs[line] = (*eqs[curated.lines[line]], *non_flat(rules.settings(line).eq))
    return eqs


def _unit_eq(rules: _MixRules, curated: CuratedMix, eqs: dict[str, EqChain], unit: str) -> EqChain:
    if unit not in eqs:
        base = curated.parents[unit]
        base_eq = _unit_eq(rules, curated, eqs, base) if base in curated.parents else eqs[base]
        eqs[unit] = (*base_eq, *non_flat(rules.settings(unit).eq))
    return eqs[unit]


def _add_unit_pans(rules: _MixRules, curated: CuratedMix, pans: dict[str, float]) -> None:
    for unit in rules.units:
        pans[unit] = _unit_pan(rules, curated, pans, unit)
    for head, target in curated.folds.items():
        if target in rules.stem_names:
            pans[head] = pans[target]


def _unit_pan(rules: _MixRules, curated: CuratedMix, pans: dict[str, float], unit: str) -> float:
    if unit not in pans:
        base = curated.parents[unit]
        base_pan = _unit_pan(rules, curated, pans, base) if base in curated.parents else pans[base]
        pans[unit] = max(-1.0, min(1.0, base_pan + _clamped_pan(rules.settings(unit).pan_percent)))
    return pans[unit]


def _curated_terms(rules: _MixRules, gains: dict[str, float], pans: dict[str, float],
                   eqs: dict[str, EqChain]) -> dict[str, _CuratedTerm]:
    """Cada unidad curada de Otros y cada cabeza plegada con su ganancia y su panorama y los de su base."""
    terms: dict[str, _CuratedTerm] = {}
    for unit in rules.units:
        base = rules.curated.parents[unit]
        base_gain = gains[OTHERS_STEM] if base == OTHERS_STEM else rules.unit_gain(base)
        terms[unit] = _CuratedTerm(rules.unit_gain(unit), base_gain, pans[unit], pans[base], eqs[unit], eqs[base])
    for head, target in rules.curated.folds.items():
        if target in rules.stem_names and OTHERS_STEM in rules.stem_names:
            terms[head] = _CuratedTerm(rules.own_gain(target), gains[OTHERS_STEM], pans[head], pans[OTHERS_STEM],
                                       eqs[head], eqs[OTHERS_STEM])
    terms.update(_line_terms(rules, pans, eqs))
    return terms


def source_pans(state: MixState, stem_names: list[str] | tuple[str, ...],
                curated: CuratedMix = NO_CURATION) -> dict[str, float]:
    """Panorama de cada archivo de pista, de -1 (izquierda) a 1 (derecha). Una hija suma su panorama al de su madre y
    una unidad curada al de su base. Una fuente curada con panorama distinto del de su base suma además el término que
    resta la base (`base_term`) con el panorama de ella."""
    rules = _MixRules(state, stem_names, curated)
    pans = _effective_pans(rules, stem_names, curated)
    eqs = _effective_eqs(rules, stem_names, curated)
    for name, term in _curated_terms(rules, source_gains(state, stem_names, curated), pans, eqs).items():
        if term.is_split():
            pans[base_term(name)] = term.base_pan
    return pans


def source_eqs(state: MixState, stem_names: list[str] | tuple[str, ...],
               curated: CuratedMix = NO_CURATION) -> dict[str, EqChain]:
    """Ecualizador de cada archivo de pista, solo de las que no son planas: una hija suena con el de su madre y después
    el suyo, una unidad curada con el de su base. Una fuente curada con panorama o ecualizador distinto del de su base
    suma además el término que resta la base (`base_term`) con el de ella."""
    rules = _MixRules(state, stem_names, curated)
    eqs = _effective_eqs(rules, stem_names, curated)
    pans = _effective_pans(rules, stem_names, curated)
    for name, term in _curated_terms(rules, source_gains(state, stem_names, curated), pans, eqs).items():
        if term.is_split():
            eqs[base_term(name)] = term.base_eq
    return {name: chain for name, chain in eqs.items() if chain}


def _difference(gain: float, base: float) -> float:
    """Lo que una fuente curada suma sobre su base; un resto de redondeo cuenta como 0 (la fuente no se lee)."""
    difference = gain - base
    return 0.0 if abs(difference) < GAIN_EPSILON else difference


def meter_gains(state: MixState, stem_names: list[str] | tuple[str, ...],
                curated: CuratedMix = NO_CURATION) -> dict[str, float]:
    """Ganancia con que se oye cada unidad curada (su volumen por el de sus madres), para su vúmetro: su archivo suena
    con la diferencia respecto de la madre (`source_gains`), que no dice cuánto se oye."""
    rules = _MixRules(state, stem_names, curated)
    return {name: rules.heard_gain(name) for name in (*rules.units, *rules.lines)}


def is_original_mix(state: MixState, stem_names: list[str] | tuple[str, ...],
                    curated: CuratedMix = NO_CURATION) -> bool:
    """Todo suena como en la grabación: entonces se reproduce el audio original, no la suma de pistas (TRK-05)."""
    if not stem_names:
        return True
    is_centered = not any(source_pans(state, stem_names, curated).values())
    return is_centered and not source_eqs(state, stem_names, curated) and source_gains(state, stem_names, curated) == source_gains(MixState(), stem_names, curated)


def part_term(track: str) -> str:
    """Clave de la fuente del mezclador con el audio MIDI de la pista."""
    return track + PART_TERM_SUFFIX


def part_gains(state: MixState, stem_names: list[str] | tuple[str, ...], tracks,
               curated: CuratedMix = NO_CURATION) -> dict[str, float]:
    """Ganancia del audio MIDI de cada parte (`tracks`, nombres de pista del mezclador) con el M, S, volumen y Yo toco
    de su carril. Un render suena solo, no por diferencia con su madre: una unidad curada toma la ganancia con que se
    oye; una hija (voz principal, coros), su volumen por el de su madre; una madre con hijas que no tienen notas propias
    (la batería entera), su volumen, y suena si ella o alguna de sus piezas tiene S. Una sección con el MIDI de sus
    líneas calla el suyo: las mismas notas suenan línea por línea, cada una con su M, S y volumen."""
    rules = _MixRules(state, stem_names, curated)
    children_of = present_children(stem_names)
    parent_of = {child: parent for parent, children in children_of.items() for child in children}
    split_sections = {curated.lines[track] for track in tracks if track in rules.lines}
    gains: dict[str, float] = {}
    for track in tracks:
        if track in split_sections:
            gains[track] = 0.0
        elif track in curated.lines:
            gains[track] = rules.heard_gain(track) if track in rules.lines else 0.0
        elif track in curated.parents:
            gains[track] = rules.unit_gain(track) if OTHERS_STEM in stem_names else 0.0
        elif track in parent_of:
            parent = parent_of[track]
            gains[track] = rules.level(parent) * rules.level(track) if rules.is_audible(track, parent) else 0.0
        elif track in stem_names:
            family = (track, *children_of.get(track, ()))
            is_soloed = any(rules.settings(name).is_soloed for name in family)
            is_audible = not rules.settings(track).is_muted and (not rules.any_solo or is_soloed)
            gains[track] = rules.level(track) if is_audible else 0.0
        else:
            gains[track] = 0.0
    return gains


def part_pans(state: MixState, stem_names: list[str] | tuple[str, ...], tracks,
              curated: CuratedMix = NO_CURATION) -> dict[str, float]:
    """Panorama del audio MIDI de cada parte: el mismo con que suena su pista separada."""
    pans = _effective_pans(_MixRules(state, stem_names, curated), stem_names, curated)
    return {track: pans.get(track, 0.0) for track in tracks}


def part_eqs(state: MixState, stem_names: list[str] | tuple[str, ...], tracks,
             curated: CuratedMix = NO_CURATION) -> dict[str, EqChain]:
    """Ecualizador del audio MIDI de cada parte: el mismo con que suena su pista separada (solo las no planas)."""
    eqs = _effective_eqs(_MixRules(state, stem_names, curated), stem_names, curated)
    return {track: eqs[track] for track in tracks if eqs.get(track)}


def line_fallback_gains(state: MixState, stem_names: list[str] | tuple[str, ...],
                        curated: CuratedMix = NO_CURATION) -> dict[str, float]:
    """Ganancia del audio MIDI (`part_term`) de las líneas hermanas cuando Yo toco elige una línea que no es limpia:
    la sección entera calla (o queda de guía) y las demás líneas suenan con su MIDI, con lo que le falta a la guía
    para llegar a su nivel. Vacío en cualquier otro caso."""
    track = state.your_part.track
    if not state.is_your_part_enabled or track not in curated.dirty_lines:
        return {}
    section = curated.lines[track]
    factor = _part_factor(state, section, curated)
    plain = state.copy()
    plain.is_your_part_enabled = False
    rules = _MixRules(plain, stem_names, curated)
    return {line: rules.heard_gain(line) * (1.0 - factor)
            for line in rules.lines if curated.lines[line] == section and line != track}
