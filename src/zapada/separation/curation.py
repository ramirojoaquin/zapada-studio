"""Curado de pistas: del resultado crudo del modelo Mega de 53 cabezas a la lista corta que ve un músico.

Funciones puras (sin leer archivos). Las matrices de bandas son potencia por fotograma y banda, con forma
(fotogramas, bandas). Portado del prototipo de curación con los mismos umbrales (docs/formats.md,
sección de curación de otros).
"""
from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from zapada.separation.stem_curation import Thresholds
from zapada.separation.stems import SILENCE_DBFS

HOP_SECONDS = 0.1
BAND_COUNT = 40
BAND_LOW_HZ = 50.0
BAND_HIGH_HZ = 16000.0
WINDOW_SAMPLES = 8192

FAMILY_NAMES = {
    "keyboard": "Teclados",
    "fretted": "Cuerdas con trastes",
    "bowed": "Cuerdas frotadas",
    "woodwind": "Maderas",
    "brass": "Metales",
    "harmonica": "Armónicas",
    "percussion": "Percusión",
    "voice": "Voces",
    "generic": "Para cualquier parte",
}


@dataclass(frozen=True)
class Entry:
    """Una cabeza del modelo en la taxonomía de la app."""

    name: str
    catalog: str | None  # nombre exacto en catalog.py, o None si el catálogo no tiene ficha
    family: str  # id de familia del catálogo
    parent: str | None
    is_family: bool = False
    group: str = ""  # grupo físico para detectar mezclas (por defecto, la familia)


def _entry(name, catalog, family, parent=None, is_family=False, group=""):
    return Entry(name, catalog, family, parent, is_family, group or family)


# cabeza -> Entry. Las cabezas de familia agrupan a sus hijas; la mezcla dentro de un mismo árbol no es dudosa.
TAXONOMY: dict[str, Entry] = {
    "strings": _entry("Cuerdas", None, "bowed", None, True, "strings"),
    "bowed_strings": _entry("Cuerdas frotadas", None, "bowed", "strings", True),
    "violin": _entry("Violín", "Violín", "bowed", "bowed_strings"),
    "viola": _entry("Viola", "Viola", "bowed", "bowed_strings"),
    "cello": _entry("Violonchelo", "Violonchelo", "bowed", "bowed_strings"),
    "double-bass": _entry("Contrabajo", "Contrabajo", "bowed", "bowed_strings"),
    "guitar": _entry("Guitarras", None, "fretted", "strings", True),
    "acoustic-guitar": _entry("Guitarra acústica", "Guitarra", "fretted", "guitar"),
    "electric-guitar": _entry("Guitarra eléctrica", "Guitarra", "fretted", "guitar"),
    "dobro": _entry("Dobro", None, "fretted", "guitar"),
    "mandolin": _entry("Mandolina", "Mandolina", "fretted", "strings"),
    "banjo": _entry("Banjo", "Banjo de 5 cuerdas", "fretted", "strings"),
    "ukulele": _entry("Ukelele", "Ukelele", "fretted", "strings"),
    "sitar": _entry("Sitar", None, "fretted", "strings"),
    "harp": _entry("Arpa", "Arpa", "keyboard", "strings"),
    "bass": _entry("Bajo", "Bajo de 4", "fretted"),
    "keys": _entry("Teclados", None, "keyboard", None, True),
    "piano": _entry("Piano", "Piano", "keyboard", "keys"),
    "digital-piano": _entry("Piano digital", "Piano", "keyboard", "keys"),
    "organ": _entry("Órgano", "Órgano", "keyboard", "keys"),
    "harpsichord": _entry("Clave", "Clave", "keyboard", "keys"),
    "synth": _entry("Sintetizador", "Sintetizador", "keyboard", "keys"),
    "accordion": _entry("Acordeón o bandoneón", None, "keyboard", None, False, "free_reed"),
    "harmonica": _entry("Armónica", "Diatónica de 10 agujeros", "harmonica", None, False, "free_reed"),
    "wind": _entry("Vientos", None, "woodwind", None, True, "wind"),
    "woodwind": _entry("Maderas", None, "woodwind", "wind", True),
    "flute": _entry("Flauta", "Flauta", "woodwind", "woodwind"),
    "clarinet": _entry("Clarinete", "Clarinete en Sib", "woodwind", "woodwind"),
    "oboe": _entry("Oboe", "Oboe", "woodwind", "woodwind"),
    "bassoon": _entry("Fagot", "Fagot", "woodwind", "woodwind"),
    "saxophone": _entry("Saxo", None, "woodwind", "woodwind"),
    "brass": _entry("Metales", None, "brass", "wind", True),
    "trumpet": _entry("Trompeta", "Trompeta en Sib", "brass", "brass"),
    "trombone": _entry("Trombón", "Trombón tenor", "brass", "brass"),
    "french-horn": _entry("Corno", "Corno en Fa", "brass", "brass"),
    "tuba": _entry("Tuba", "Tuba", "brass", "brass"),
    "drums": _entry("Batería", "Batería", "percussion", "percussion", True),
    "kick": _entry("Bombo", "Batería", "percussion", "drums"),
    "snare": _entry("Redoblante", "Batería", "percussion", "drums"),
    "hh": _entry("Hi-hat", "Batería", "percussion", "drums"),
    "toms": _entry("Toms", "Batería", "percussion", "drums"),
    "percussion": _entry("Percusión", None, "percussion", None, True),
    "congas": _entry("Congas", "Congas", "percussion", "percussion"),
    "tambourine": _entry("Pandereta", None, "percussion", "percussion"),
    "triangle": _entry("Triángulo", None, "percussion", "percussion"),
    "timpani": _entry("Timbales sinfónicos", "Timbales sinfónicos", "percussion", "percussion"),
    "bells": _entry("Campanas", None, "percussion", "percussion"),
    "glockenspiel": _entry("Glockenspiel", "Glockenspiel", "percussion", "percussion"),
    "marimba": _entry("Marimba", "Marimba", "percussion", "percussion"),
    "wind-chimes": _entry("Campanillas de viento", None, "percussion", "percussion"),
    "vocal": _entry("Voces", None, "voice", None, True),
    "lead-vocal": _entry("Voz principal", None, "voice", "vocal"),
    "back-vocal": _entry("Coros", "Coros", "voice", "vocal"),
}

# Stem ya separado por BS-Roformer SW -> cabezas de Mega que ese stem ya cubre (no se piden sobre "Otros").
SEPARATED_COVERS: dict[str, list[str]] = {
    "bass": ["bass", "double-bass"],
    "piano": ["piano", "digital-piano"],
    "guitar": ["guitar", "electric-guitar", "acoustic-guitar"],
    "vocals": ["vocal", "lead-vocal", "back-vocal"],
    "drums": ["drums", "kick", "snare", "hh", "toms"],
}

# Cabezas cuyo nombre no alcanza para saber qué instrumento es: se pregunta al usuario o queda dudoso.
AMBIGUOUS: dict[str, dict] = {
    "accordion": {
        "name": "Acordeón o bandoneón (dudoso)",
        "question": "¿Es un bandoneón, un acordeón o una concertina? Suenan igual con voces de bandoneón.",
        "candidates": ["Bandoneón", "Acordeón de botones", "Acordeón, lado piano", "Concertina"],
    },
    "bass": {
        "name": "Bajo o contrabajo (dudoso)",
        "question": "¿Es un bajo eléctrico o un contrabajo?",
        "candidates": ["Bajo de 4", "Contrabajo"],
    },
    "harpsichord": {
        "name": "Clave (dudoso)",
        "question": "¿Es un clave o un teclado de sonido punteado (piano, guitarra o arpa)?",
        "candidates": ["Clave", "Piano", "Arpa"],
    },
    "viola": {
        "name": "Viola o violín (dudoso)",
        "question": "¿Es una viola o un violín tocando grave?",
        "candidates": ["Viola", "Violín"],
    },
    "oboe": {
        "name": "Oboe o corno inglés (dudoso)",
        "question": "¿Es un oboe o un corno inglés?",
        "candidates": ["Oboe", "Corno inglés"],
    },
    "harmonica": {
        "name": "Armónica o melódica (dudoso)",
        "question": "¿Es una armónica o una melódica?",
        "candidates": ["Diatónica de 10 agujeros", "Cromática de 12 agujeros", "Melódica"],
    },
}


@dataclass
class Head:
    """Una cabeza ya medida: lo que sale de leer su wav y su nivel."""

    key: str  # "pase/cabeza"
    head: str
    stem: str
    level_db: float  # relativo a la entrada del pase
    input_level_db: float  # nivel absoluto de la entrada del pase
    band: np.ndarray | None = None
    rms_db: np.ndarray | None = None
    active_seconds: float | None = None
    active_pct: float | None = None


# ---------------------------------------------------------------- señal

def frame_features(signal: np.ndarray, sample_rate: int) -> tuple[np.ndarray, np.ndarray]:
    """Nivel RMS en dB por bloque de 0.1 s y potencia por banda logarítmica, de una señal mono."""
    hop = round(sample_rate * HOP_SECONDS)
    frames = (len(signal) - WINDOW_SAMPLES) // hop + 1
    index = np.arange(WINDOW_SAMPLES)[None, :] + hop * np.arange(frames)[:, None]
    spectrum = np.abs(np.fft.rfft(signal[index] * np.hanning(WINDOW_SAMPLES).astype(signal.dtype), axis=1)) ** 2
    freqs = np.fft.rfftfreq(WINDOW_SAMPLES, 1 / sample_rate)
    edges = np.geomspace(BAND_LOW_HZ, BAND_HIGH_HZ, BAND_COUNT + 1)
    band = np.stack([spectrum[:, (freqs >= edges[i]) & (freqs < edges[i + 1])].sum(1) for i in range(BAND_COUNT)], 1)
    blocks = len(signal) // hop
    rms = np.sqrt((signal[: blocks * hop].reshape(blocks, hop) ** 2).mean(1) + 1e-12)
    return 20 * np.log10(rms + 1e-12), band.astype(np.float32)


def active_stats(rms_db: np.ndarray, floor_db: float) -> tuple[float, float]:
    """Segundos y porcentaje del tema con nivel por encima del piso."""
    active = rms_db > floor_db
    return float(active.sum() * HOP_SECONDS), float(active.mean() * 100)


def empty_reason(head: Head, th: Thresholds) -> str | None:
    """Motivo por el que la cabeza está vacía, o None si tiene contenido."""
    if head.level_db < th.empty_level_db:
        return f"nivel {head.level_db:.1f} dB bajo la entrada (mínimo {th.empty_level_db:.0f} dB)"
    if head.active_pct is not None and head.active_pct < th.empty_active_pct:
        return f"activa solo {head.active_seconds:.0f} s ({head.active_pct:.1f}% del tema, mínimo {th.empty_active_pct:.0f}%)"
    return None


def band_similarity(first: np.ndarray, second: np.ndarray) -> float:
    """Coseno entre las envolventes de magnitud por banda a lo largo del tiempo (1 = misma señal, aunque suene más bajo)."""
    frames = min(len(first), len(second))
    a, b = np.sqrt(first[:frames]), np.sqrt(second[:frames])
    denominator = np.sqrt((a * a).sum() * (b * b).sum())
    return float((a * b).sum() / denominator) if denominator > 0 else 0.0


def similarity_matrix(keys: list[str], bands: dict[str, np.ndarray]) -> dict[tuple[str, str], float]:
    matrix = {}
    for i, first in enumerate(keys):
        for second in keys[i + 1:]:
            value = band_similarity(bands[first], bands[second])
            matrix[(first, second)] = matrix[(second, first)] = value
    return matrix


def pair_similarity(matrix: dict[tuple[str, str], float], first: str, second: str) -> float:
    return 1.0 if first == second else matrix[(first, second)]


def cluster_by_similarity(keys: list[str], matrix: dict[tuple[str, str], float], threshold: float) -> list[list[str]]:
    """Agrupamiento jerárquico de enlace promedio: junta de a pares mientras la similitud media supere el umbral."""
    clusters = [[key] for key in keys]
    while len(clusters) > 1:
        best, best_pair = threshold, None
        for i, first in enumerate(clusters):
            for j in range(i + 1, len(clusters)):
                mean = np.mean([pair_similarity(matrix, a, b) for a in first for b in clusters[j]])
                if mean >= best:
                    best, best_pair = mean, (i, j)
        if best_pair is None:
            break
        i, j = best_pair
        clusters[i] = clusters[i] + clusters[j]
        del clusters[j]
    return clusters


# ---------------------------------------------------------------- taxonomía

def ancestors(head: str) -> list[str]:
    chain = []
    parent = TAXONOMY[head].parent
    while parent:
        chain.append(parent)
        parent = TAXONOMY[parent].parent
    return chain


def depth(head: str) -> int:
    return len(ancestors(head))


def is_descendant(head: str, ancestor: str) -> bool:
    return ancestor in ancestors(head)


def is_related(first: str, second: str) -> bool:
    return first == second or is_descendant(first, second) or is_descendant(second, first)


def name_cluster(members: list[str], heads: dict[str, Head], matrix: dict[tuple[str, str], float]) -> str:
    """Cabeza más específica que explica el grupo: una no familiar con mayor similitud media; si no, la familia más profunda."""
    specific = [key for key in members if not TAXONOMY[heads[key].head].is_family]
    if specific:
        def score(key):
            others = [pair_similarity(matrix, key, other) for other in members if other != key]
            return (round(float(np.mean(others)), 2) if others else 1.0, heads[key].level_db)
        return max(specific, key=score)
    return max(members, key=lambda key: (depth(heads[key].head), heads[key].level_db))


QUESTION_AMBIGUOUS = "ambiguous-head"
QUESTION_INDISTINGUISHABLE = "indistinguishable-head"
QUESTION_TEXT = "text"

# Frases que escribían las curaciones anteriores (la pregunta guardada como oración en español): solo sirven para
# reconocerlas al leer un curation.json viejo y pasarlas a datos.
_LEGACY_MIXED_SUFFIX = re.compile(r" El mismo sonido lo detectaron cabezas de otras familias: (.+)\.$")
_LEGACY_INDISTINGUISHABLE = re.compile(r"^El modelo no distingue (.+) de otros instrumentos\. ¿Cuál es\?$")


@dataclass(frozen=True)
class DoubtQuestion:
    """La pregunta de una pista dudosa como dato, no como oración: la interfaz arma la frase en su idioma.

    `kind` es QUESTION_AMBIGUOUS (la cabeza `head` está en AMBIGUOUS y su pregunta es la de la tabla),
    QUESTION_INDISTINGUISHABLE (el modelo no distingue `head` de otros instrumentos) o QUESTION_TEXT (una oración
    guardada que no se reconoció: se muestra tal cual en `text`). `mixed_with` son las cabezas de otras familias que
    detectaron el mismo sonido."""

    kind: str
    head: str = ""
    mixed_with: tuple[str, ...] = ()
    text: str = ""

    def to_dict(self) -> dict:
        if self.kind == QUESTION_TEXT:
            return {"type": self.kind, "text": self.text}
        return {"type": self.kind, "head": self.head, "mixed_with": list(self.mixed_with)}


def parse_question(raw: dict | str | None) -> DoubtQuestion | None:
    """La pregunta de un curation.json: el formato de datos, o la oración en español de los archivos anteriores (se
    reconoce por sus frases conocidas; si no se reconoce queda como texto). None si no hay pregunta."""
    if not raw:
        return None
    if isinstance(raw, dict):
        kind = raw["type"]
        if kind == QUESTION_TEXT:
            return DoubtQuestion(kind, text=str(raw["text"]))
        if kind not in (QUESTION_AMBIGUOUS, QUESTION_INDISTINGUISHABLE):
            raise ValueError(f"tipo de pregunta desconocido {kind!r}")
        return DoubtQuestion(kind, str(raw["head"]), tuple(str(head) for head in raw.get("mixed_with") or ()))
    sentence = str(raw)
    heads_by_name = {entry.name: head for head, entry in TAXONOMY.items()}
    mixed: list[str] = []
    base = sentence
    suffix = _LEGACY_MIXED_SUFFIX.search(sentence)
    if suffix:
        mixed = [heads_by_name.get(name) for name in suffix.group(1).split(", ")]
        base = sentence[:suffix.start()]
    if None not in mixed:
        for head, ambiguity in AMBIGUOUS.items():
            if base == ambiguity["question"]:
                return DoubtQuestion(QUESTION_AMBIGUOUS, head, tuple(mixed))
        generic = _LEGACY_INDISTINGUISHABLE.match(base)
        head = next((key for key, entry in TAXONOMY.items() if generic and entry.name.lower() == generic.group(1)), None)
        if head is not None:
            return DoubtQuestion(QUESTION_INDISTINGUISHABLE, head, tuple(mixed))
    return DoubtQuestion(QUESTION_TEXT, text=sentence)


def assess_doubt(members: list[str], name_key: str, heads: dict[str, Head]) -> dict | None:
    """Pregunta al usuario si la cabeza es ambigua o si el grupo mezcla instrumentos de familias distintas. La
    pregunta es un DoubtQuestion; los candidatos y el nombre guardado siguen en español."""
    name_head = heads[name_key].head
    others = [heads[key].head for key in members if key != name_key]
    mixed = [head for head in others if not is_related(head, name_head) and TAXONOMY[head].group != TAXONOMY[name_head].group
             and not TAXONOMY[head].is_family]
    ambiguity = AMBIGUOUS.get(name_head)
    if ambiguity is None and not mixed:
        return None
    mixed = list(dict.fromkeys(mixed))
    if ambiguity:
        candidates = list(ambiguity["candidates"])
        kind, name = QUESTION_AMBIGUOUS, ambiguity["name"]
    else:
        candidates = [TAXONOMY[name_head].name]
        kind, name = QUESTION_INDISTINGUISHABLE, f"{TAXONOMY[name_head].name} (dudoso)"
    for head in mixed:
        label = TAXONOMY[head].name
        if label not in candidates:
            candidates.append(label)
    return {"name": name, "question": DoubtQuestion(kind, name_head, tuple(mixed)), "candidates": candidates,
            "mixed_with": mixed}


# ---------------------------------------------------------------- subdivisión

def explained_ratio(parent: np.ndarray, children: list[np.ndarray]) -> float:
    """Parte de la energía del padre que la suma de los hijos cubre (1 menos el residual positivo)."""
    frames = min(len(parent), *(len(child) for child in children))
    parent = parent[:frames]
    covered = sum(child[:frames] for child in children)
    return float(1 - np.maximum(parent - covered, 0).sum() / parent.sum())


def energy_share(parent: np.ndarray, child: np.ndarray) -> float:
    frames = min(len(parent), len(child))
    return float(child[:frames].sum() / parent[:frames].sum())


def containment(weak: np.ndarray, strong: np.ndarray) -> float:
    """Parte de la energía de la cabeza débil que cae en celdas (tiempo, banda) donde la fuerte suena igual o más.

    Es asimétrica: una filtración (sombra) de X queda casi toda dentro de X, pero X no queda dentro de ella.
    """
    frames = min(len(weak), len(strong))
    return float(np.minimum(weak[:frames], strong[:frames]).sum() / weak[:frames].sum())


def find_shadow(key: str, heads: dict[str, Head], th: Thresholds,
                related: Callable[[str, str], bool] | None = None) -> dict | None:
    """Cabeza más fuerte del mismo stem, sin parentesco taxonómico, de la que esta es filtración; None si no hay.
    `related` says which heads are kin (the taxonomy by default; the SW tracks are only kin of themselves)."""
    related = related or is_related
    weak = heads[key]
    best = None
    for other_key, other in heads.items():
        gap = other.level_db - weak.level_db
        if other.stem != weak.stem or gap < th.shadow_gap_db or related(weak.head, other.head):
            continue
        value = containment(weak.band, other.band)
        if value >= th.shadow_containment and (best is None or value > best["containment"]):
            best = {"of": other_key, "containment": value, "gap_db": gap, "similarity": band_similarity(weak.band, other.band)}
    return best


def covered_heads(kept_levels: dict[str, float]) -> dict[str, dict]:
    """Heads that a SW track the curation kept already covers: head -> {stem, level_db}. `kept_levels` are the kept
    SW tracks with their level relative to the mix."""
    return {head: {"stem": stem, "level_db": level}
            for stem, level in kept_levels.items()
            for head in SEPARATED_COVERS.get(stem, [])}


def is_same_track(first: str, second: str) -> bool:
    """Kinship of the SW tracks: each one is a different instrument, so a track is only kin of itself."""
    return first == second


def curate_stems(heads: dict[str, Head], th: Thresholds, leak_ceiling_db: float) -> list[dict]:
    """The SW tracks that go to Discarded, with the rules of the Mega heads on their own scale (`th`, from
    stem_curation.stem_thresholds_for): empty (level or activity below the thresholds, relative to the mix) or, below
    `leak_ceiling_db`, a leak of a louder track. `heads` are the SW tracks as heads of the "mix" pass. There is no
    fusion by similarity nor families: the 6 tracks are always different instruments."""
    discarded = []
    candidates = {}
    for key, head in heads.items():
        reason = empty_reason(head, th)
        if reason:
            discarded.append({"key": key, "head": head.head, "stem": head.stem, "kind": "empty", "reason": reason,
                              "level_db": head.level_db})
        elif head.band is not None:
            candidates[key] = head
    for key, head in candidates.items():
        if head.level_db >= leak_ceiling_db:
            continue
        shadow = find_shadow(key, candidates, th, is_same_track)
        if shadow:
            discarded.append({"key": key, "head": head.head, "stem": head.stem, "kind": "leak",
                              "level_db": head.level_db, "of": shadow["of"],
                              "reason": f"filtración de {candidates[shadow['of']].head}: contención "
                                        f"{shadow['containment']:.2f}, {shadow['gap_db']:.1f} dB más baja",
                              **{name: shadow[name] for name in ("containment", "gap_db", "similarity")}})
    return discarded


@dataclass
class Cluster:
    members: list[str]
    name_key: str
    family_key: str | None = None
    aliases: list[dict] = field(default_factory=list)


def propose_subdivision(family: Head, family_band: np.ndarray, candidates: list[tuple[str, np.ndarray]], th: Thresholds) -> dict:
    """Decide si una familia se muestra como una pista o subdividida.

    candidates son (clave, banda) de los grupos hijos distintos entre sí. Cuentan los que aportan al menos
    child_min_share de la energía de la familia; se subdivide con 2 o más que expliquen al menos explained_min.
    """
    shares = {key: energy_share(family_band, band) for key, band in candidates}
    significant = [(key, band) for key, band in candidates if shares[key] >= th.child_min_share]
    minor = [key for key, _ in candidates if shares[key] < th.child_min_share]
    explained = explained_ratio(family_band, [band for _, band in significant]) if significant else 0.0
    suggested = "children" if len(significant) >= 2 and explained >= th.explained_min else "family"
    return {
        "suggested": suggested,
        "significant": [key for key, _ in significant],
        "minor": minor,
        "shares": shares,
        "explained": explained,
    }


# ---------------------------------------------------------------- curado completo

def track_dict(cluster: Cluster, heads: dict[str, Head], doubt: dict | None) -> dict:
    head = heads[cluster.name_key]
    entry = TAXONOMY[head.head]
    return {
        "key": cluster.name_key,
        "head": head.head,
        "stem": head.stem,
        "name": doubt["name"] if doubt else entry.name,
        "catalog": entry.catalog,
        "family": entry.family,
        "family_name": FAMILY_NAMES[entry.family],
        "level_db": head.level_db,
        "active_seconds": head.active_seconds,
        "active_pct": head.active_pct,
        "doubtful": doubt is not None,
        "question": doubt["question"].to_dict() if doubt else None,
        "candidates": doubt["candidates"] if doubt else [],
        "aliases": cluster.aliases,
    }


def build_aliases(members: list[str], name_key: str, heads: dict[str, Head], matrix: dict[tuple[str, str], float]) -> list[dict]:
    return [
        {"key": key, "head": heads[key].head, "stem": heads[key].stem, "name": TAXONOMY[heads[key].head].name,
         "similarity": pair_similarity(matrix, name_key, key), "level_db": heads[key].level_db}
        for key in members if key != name_key
    ]


def iterate_tracks(units: list[dict]):
    for unit in units:
        yield unit["track"]
        yield from unit.get("children", [])


def fold_dict(members: list[str], twins: list[str], pool: dict[str, Head], matrix: dict[tuple[str, str], float], covered: dict[str, dict]) -> dict:
    """Contenido de "other" que pertenece a un instrumento con stem propio: se suma a ese stem.

    Los alias (cabezas con el mismo sonido, como guitar y electric-guitar) se suman una sola vez: se elige la cabeza
    cubierta más fuerte y las demás quedan anotadas como alias.
    """
    representative = max(twins, key=lambda key: pool[key].level_db)
    head = pool[representative]
    stem = covered[head.head]["stem"]
    return {"key": representative, "head": head.head, "stem": head.stem, "target": stem, "sw_level_db": covered[head.head]["level_db"],
            "level_db": head.level_db, "active_seconds": head.active_seconds, "active_pct": head.active_pct,
            "aliases": build_aliases(members, representative, pool, matrix)}


def curate(heads: dict[str, Head], th: Thresholds = Thresholds(), covered: dict[str, dict] | None = None) -> dict:
    """Lista de unidades (pista o familia con hijas), cabezas descartadas con su motivo y contenido a plegar en stems de SW.

    covered son las cabezas que un stem de SW audible ya cubre. Las de "other" que no están vacías no se muestran como
    pista nueva: se pliegan en ese stem (folds), una sola vez por grupo de alias.
    """
    covered = covered or {}
    discarded = []
    kept, references = {}, {}
    for key, head in heads.items():
        reason = empty_reason(head, th)
        if reason:
            discarded.append({"key": key, "head": head.head, "stem": head.stem, "kind": "empty", "reason": reason, "level_db": head.level_db})
        elif head.stem == "other" and head.head in covered:
            references[key] = head
        else:
            kept[key] = head
    for key in list(kept):
        shadow = find_shadow(key, kept, th)
        if shadow:
            discarded.append({"key": key, "head": kept[key].head, "stem": kept[key].stem, "kind": "leak", "level_db": kept[key].level_db,
                              "reason": f"filtración de {TAXONOMY[kept[shadow['of']].head].name}: contención {shadow['containment']:.2f}, {shadow['gap_db']:.1f} dB más baja, similitud {shadow['similarity']:.2f}",
                              "of": shadow["of"], **{k: shadow[k] for k in ("containment", "gap_db", "similarity")}})
    leaks = {d["key"] for d in discarded if d["kind"] == "leak"}
    kept = {key: head for key, head in kept.items() if key not in leaks}
    pool = {**kept, **references}
    order = sorted(pool, key=lambda key: -pool[key].level_db)
    matrix = similarity_matrix(order, {key: pool[key].band for key in order})
    clusters, folds = [], []
    groups = [members for stem in sorted({pool[key].stem for key in order})
              for members in cluster_by_similarity([key for key in order if pool[key].stem == stem], matrix, th.cluster_similarity)]
    for members in groups:
        twins = [key for key in members if key in references]
        if twins:
            folds.append(fold_dict(members, twins, pool, matrix, covered))
            continue
        name_key = name_cluster(members, kept, matrix)
        families = [key for key in members if TAXONOMY[kept[key].head].is_family]
        family_key = max(families, key=lambda key: kept[key].level_db) if families else None
        clusters.append(Cluster(members, name_key, family_key, build_aliases(members, name_key, kept, matrix)))
    units, absorbed = [], set()
    for cluster in sorted(clusters, key=lambda c: (depth(kept[c.family_key].head) if c.family_key else 99)):
        if id(cluster) in absorbed:
            continue
        track = track_dict(cluster, kept, assess_doubt(cluster.members, cluster.name_key, kept))
        if cluster.family_key is None:
            units.append({"kind": "track", "track": track})
        else:
            units.append(_family_unit(cluster, clusters, absorbed, kept, matrix, track, discarded, th))
    shown = {track["key"] for track in iterate_tracks(units)}
    for track in iterate_tracks(units):
        for alias in track["aliases"]:
            if alias["key"] not in shown:
                shown.add(alias["key"])
                discarded.append({"key": alias["key"], "head": alias["head"], "stem": alias["stem"], "kind": "redundant",
                                  "reason": f"redundante con {track['name']} a similitud {alias['similarity']:.2f}",
                                  "into": track["key"], "similarity": alias["similarity"], "level_db": alias["level_db"]})
    mark_same_instrument(units)
    units.sort(key=lambda unit: -unit["track"]["level_db"])
    return {"units": units, "discarded": discarded, "folds": folds, "thresholds": th.__dict__}


def mark_same_instrument(units: list[dict]) -> None:
    """Un mismo instrumento en stems distintos (el bajo en la pista de bajo y su resto en Otros) no se fusiona por similitud; se avisa."""
    tracks = list(iterate_tracks(units))
    for track in tracks:
        track["also_in"] = sorted({other["stem"] for other in tracks if other["head"] == track["head"] and other["stem"] != track["stem"]})


def _family_unit(cluster, clusters, absorbed, kept, matrix, specific_track, discarded, th) -> dict:
    family = kept[cluster.family_key]
    family_name = TAXONOMY[family.head].name
    self_specific = not TAXONOMY[kept[cluster.name_key].head].is_family
    family_cluster = Cluster(cluster.members, cluster.family_key, cluster.family_key,
                             build_aliases(cluster.members, cluster.family_key, kept, matrix))
    family_track = track_dict(family_cluster, kept, assess_doubt(cluster.members, cluster.family_key, kept))
    others = [other for other in clusters if other is not cluster and id(other) not in absorbed
              and kept[other.name_key].stem == family.stem and is_descendant(kept[other.name_key].head, family.head)]
    candidates = ([(cluster.name_key, kept[cluster.name_key].band)] if self_specific else []) + [(o.name_key, kept[o.name_key].band) for o in others]
    if not candidates:
        return {"kind": "track", "track": family_track}
    verdict = propose_subdivision(family, family.band, candidates, th)
    by_name = {cluster.name_key: cluster, **{o.name_key: o for o in others}}
    for key in verdict["minor"]:
        if key != cluster.name_key:
            absorbed.add(id(by_name[key]))
            discarded.append({"key": key, "head": kept[key].head, "stem": kept[key].stem, "kind": "minor",
                              "reason": f"aporta solo {verdict['shares'][key] * 100:.1f}% de la energía de {family_name}", "level_db": kept[key].level_db})
    children = []
    for key in verdict["significant"]:
        child = by_name[key]
        absorbed.add(id(child))
        children.append(specific_track if key == cluster.name_key else track_dict(child, kept, assess_doubt(child.members, child.name_key, kept)))
    subdivision = {"family": family_name, "explained": verdict["explained"], "shares": verdict["shares"]}
    if len(children) == 1 and self_specific and verdict["significant"][0] == cluster.name_key:
        specific_track["alternative_family"] = family_name
        return {"kind": "track", "track": specific_track, "subdivision": subdivision}
    if not children:
        return {"kind": "track", "track": family_track}
    return {"kind": "family", "track": family_track, "children": children, "suggested": verdict["suggested"], "subdivision": subdivision}


# Techo de la pista plegada: si la suma pasa de este pico se baja entera (gain_db) para no recortar.
FOLD_CEILING = 0.98


def signal_level_db(signal: np.ndarray) -> float:
    """Nivel RMS de una señal (todas las muestras y canales) en dBFS; SILENCE_DBFS si es silencio del todo."""
    energy = float(np.mean(np.square(signal, dtype=np.float64)))
    return round(10 * math.log10(energy), 2) if energy > 0 else SILENCE_DBFS


def fold_into(base: np.ndarray, added: list[np.ndarray]) -> tuple[np.ndarray, dict]:
    """Suma a una pista SW las cabezas plegadas (MEGA-07); señales con forma (muestras, canales).

    Devuelve la pista sumada, lista para escribir, y sus niveles: `before_db` y `after_db` son el nivel de la pista antes
    y después de sumar, `delta_db` la ganancia sumada que muestra la app (lo que aporta "otros", la misma medida que
    results/curated.json) y `gain_db` la baja aplicada después a toda la pista para no recortar (0 si no hizo falta).
    La baja no entra en `delta_db`: es volumen de la pista escrita, no contenido."""
    summed = base.copy()
    for signal in added:
        length = min(len(summed), len(signal))
        summed[:length] += signal[:length]
    before_db, after_db = signal_level_db(base), signal_level_db(summed)
    peak = float(np.abs(summed).max()) if summed.size else 0.0
    gain_db = round(20 * math.log10(FOLD_CEILING / peak), 2) if peak > FOLD_CEILING else 0.0
    if gain_db:
        summed *= np.float32(10 ** (gain_db / 20))
    return summed, {"before_db": before_db, "after_db": after_db, "delta_db": round(after_db - before_db, 2),
                    "gain_db": gain_db}


CURATION_VERSION = 3
# Versions still read: 2 has only the curation of "other" (written before curate-stems existed).
READABLE_CURATION_VERSIONS = (2, CURATION_VERSION)
CURATION_FILE_NAME = "curation.json"
