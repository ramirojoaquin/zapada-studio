"""Modo de una obra (piano solo, banda u orquesta) y la regla que lo detecta. Contrato en docs/formats.md.

Solo usa la biblioteca estándar para que lo importen todos los entornos. La regla de detección es una función pura
sobre los puntajes de CLAP y la medición de energía por pista (detect_mode.py las obtiene con los motores).
"""
from __future__ import annotations

from dataclasses import dataclass, field

MODE_PIANO_SOLO = "piano_solo"
MODE_BAND = "band"
MODE_ORCHESTRA = "orchestra"
MODES = (MODE_PIANO_SOLO, MODE_BAND, MODE_ORCHESTRA)
# Lo que elige el usuario al importar: además de los modos, dejar que la app lo detecte.
MODE_DETECT = "detect"
MODE_CHOICES = (MODE_DETECT, *MODES)

CHOSEN_BY_USER = "user"
CHOSEN_BY_DETECTION = "detection"

# Grupos de etiquetas de CLAP: la probabilidad de un grupo es la suma de la de sus etiquetas.
GROUP_PIANO = "piano"
GROUP_ORCHESTRA = "orchestra"
GROUP_BAND = "many"
CLAP_GROUPS = (GROUP_PIANO, GROUP_ORCHESTRA, GROUP_BAND)
# Etiquetas de cada grupo (las de la prueba de detección sobre piezas de piano, banda y orquesta).
CLAP_LABELS = {
    GROUP_PIANO: ("solo piano", "classical piano solo", "a person playing a piano alone", "grand piano recital"),
    GROUP_ORCHESTRA: ("symphony orchestra", "orchestral film score with strings and brass", "string quartet",
                      "orchestra with choir", "cinematic orchestral music"),
    GROUP_BAND: ("rock band with drums and bass", "singer with acoustic guitar", "pop song with vocals and drums",
                 "latin band with percussion and vocals", "piano and singing", "jazz combo", "electronic music",
                 "full band playing live"),
}
# Probabilidad mínima de CLAP para considerar piano solo (medida en piezas de piano, banda y orquesta de prueba).
PIANO_MIN_PROBABILITY = 0.6
# Con CLAP alto de piano, la separación de una muestra corta tiene que confirmarlo: el piano lleva al menos esta
# parte de la energía y las demás pistas (voz, bajo, batería, guitarra) juntas menos de OTHER_STEMS_MAX_SHARE.
PIANO_MIN_STEM_SHARE = 0.5
OTHER_STEMS_MAX_SHARE = 0.15
# Si orquesta y banda se llevan menos que esto de diferencia, la detección es dudosa: queda banda como valor
# provisorio y la importación le pregunta al usuario (candidate_modes).
DOUBTFUL_MARGIN = 0.2
# Pistas que cuentan como "otros instrumentos" en la comprobación de piano solo.
OTHER_INSTRUMENT_STEMS = ("vocals", "bass", "drums", "guitar")


@dataclass(frozen=True)
class ModeChoice:
    """Modo de la obra: `value` es uno de MODES; `scores` guarda lo que midió la detección (vacío si lo eligió el
    usuario)."""

    value: str
    chosen_by: str
    doubtful: bool = False
    scores: dict = field(default_factory=dict)

    def to_payload(self) -> dict:
        payload: dict = {"value": self.value, "chosen_by": self.chosen_by}
        if self.chosen_by == CHOSEN_BY_DETECTION:
            payload["doubtful"] = self.doubtful
            payload["scores"] = self.scores
        return payload


def read_mode(document: dict) -> ModeChoice | None:
    """El modo guardado en obra.json, o None si la obra todavía no tiene (las obras anteriores a los modos)."""
    stored = document.get("mode")
    if not isinstance(stored, dict) or stored.get("value") not in MODES:
        return None
    scores = stored.get("scores")
    return ModeChoice(stored["value"], str(stored.get("chosen_by") or CHOSEN_BY_USER), bool(stored.get("doubtful")),
                      scores if isinstance(scores, dict) else {})


def mode_value(document: dict) -> str:
    """El valor del modo de la obra, o "" si no tiene."""
    choice = read_mode(document)
    return choice.value if choice else ""


def stem_shares(energy_by_stem: dict[str, float]) -> dict[str, float]:
    """La parte de la energía total que lleva cada pista (todas en cero si no hay energía)."""
    total = sum(energy_by_stem.values())
    return {name: (energy / total if total > 0 else 0.0) for name, energy in energy_by_stem.items()}


def is_piano_confirmed(shares: dict[str, float]) -> bool:
    """El piano lleva la mitad de la energía o más y voz, bajo, batería y guitarra juntos menos del 15 %."""
    others = sum(shares.get(name, 0.0) for name in OTHER_INSTRUMENT_STEMS)
    return shares.get("piano", 0.0) >= PIANO_MIN_STEM_SHARE and others < OTHER_STEMS_MAX_SHARE


def needs_stem_check(clap: dict[str, float]) -> bool:
    """Solo si CLAP ve piano solo vale la pena separar una muestra para confirmarlo."""
    return clap.get(GROUP_PIANO, 0.0) >= PIANO_MIN_PROBABILITY


def decide_mode(clap: dict[str, float], shares: dict[str, float] | None) -> ModeChoice:
    """Elige el modo con la probabilidad media de cada grupo de CLAP y, si el piano es candidato, la energía por pista.

    Piano solo exige CLAP de piano >= 0.6 y la comprobación por pistas (`shares` es None si no se corrió). Si no, se
    compara orquesta contra banda; con menos de DOUBTFUL_MARGIN de diferencia la detección es dudosa y queda banda
    como valor provisorio (no pierde nada: separa y transcribe el piano que haya) hasta que el usuario conteste."""
    scores = {group: round(float(clap.get(group, 0.0)), 4) for group in CLAP_GROUPS}
    report: dict = {"clap": scores}
    if shares is not None:
        report["stem_shares"] = {name: round(value, 4) for name, value in shares.items()}
    if needs_stem_check(scores) and shares is not None and is_piano_confirmed(shares):
        return ModeChoice(MODE_PIANO_SOLO, CHOSEN_BY_DETECTION, False, report)
    orchestra, band = scores[GROUP_ORCHESTRA], scores[GROUP_BAND]
    if abs(orchestra - band) < DOUBTFUL_MARGIN:
        return ModeChoice(MODE_BAND, CHOSEN_BY_DETECTION, True, report)
    return ModeChoice(MODE_ORCHESTRA if orchestra > band else MODE_BAND, CHOSEN_BY_DETECTION, False, report)


def candidate_modes(choice: ModeChoice) -> tuple[str, ...]:
    """Los modos posibles según la detección: el elegido si es segura; banda y orquesta si es dudosa (la regla solo
    duda entre esos dos: piano solo exige su comprobación por pistas y, si no la pasa, no es candidato)."""
    if choice.doubtful:
        return (MODE_BAND, MODE_ORCHESTRA)
    return (choice.value,)
