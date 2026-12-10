"""Cómo pasan a notas las salidas de Basic Pitch (TRN-02): umbrales, las 2 pasadas y la unión de sus eventos.

Basic Pitch da por cuadro la probabilidad de inicio de nota y la de nota sonando; su función
`model_output_to_notes` abre una nota donde el inicio pasa `ONSET_THRESHOLD` y la sigue mientras la nota pase el
umbral de cuadro; con `melodia_trick` arma además notas sin ataque desde los cuadros que pasan ese umbral. Acá van 2
pasadas sobre la misma salida del modelo (ver docs/app.md, "Cobertura de las notas de Basic Pitch"):

1. La de siempre: umbral de cuadro 0,3 con melodia (las notas sostenidas que no tienen un ataque claro).
2. La de los ataques: las notas que abre un ataque siguen mientras el cuadro pase 0,15, sin melodia. En una pista
   separada los golpes cortos (el órgano en contratiempo de una obra de banda, las voces de los coros) tienen el ataque claro pero
   la nota repartida entre los sonidos del acorde, de 0,2 a 0,4, y con 0,3 se cortaban antes de durar 80 ms.
   Melodia con 0,15 armaba notas en silencio: por eso esta pasada va sin melodia.

De la pasada de ataques se descartan las notas que la primera no tiene (ninguna de la misma altura las pisa) y que
caen un armónico arriba (octava, 12.ª, 2 octavas, 17.ª o 19.ª) de otra nota más fuerte que suena a la vez: en una
guitarra limpia el ataque de cada nota enciende sus armónicos, y con 0,15 esos armónicos llegaban a durar 80 ms y
bajaban la precisión de 0,78 a 0,55 en las escalas de Guitar-TECHS.

Las 2 dan eventos de la misma nota, que se unen por altura: los que se pisan quedan en uno, del primer inicio al
último final, con la intensidad mayor.

Solo usa Python: lo importa el motor de altura (extra `pitch`) y lo prueba la app.
"""
from __future__ import annotations

from bisect import bisect_left

# Umbrales y largo mínimo de nota (los de Basic Pitch por omisión salvo el largo: 80 ms en lugar de 128 ms, para no
# perder las corcheas rápidas del bajo).
ONSET_THRESHOLD = 0.5
FRAME_THRESHOLD = 0.3
ATTACK_FRAME_THRESHOLD = 0.15
MIN_NOTE_SECONDS = 0.08
# Las pasadas: (umbral de cuadro, con melodia).
NOTE_PASSES = ((FRAME_THRESHOLD, True), (ATTACK_FRAME_THRESHOLD, False))
# Semitonos de los armónicos 2 a 6 sobre la fundamental: octava, 12.ª, 2 octavas, 17.ª y 19.ª.
OVERTONE_SEMITONES = frozenset((12, 19, 24, 28, 31))


def merge_note_passes(sustained: list[dict], attack: list[dict]) -> list[dict]:
    """Une los eventos de la pasada de siempre y los de la de ataques (ver el docstring del módulo): las notas de
    ataque que ninguna de la misma altura de la primera pisa y que son armónico de una más fuerte que suena a la vez
    no entran."""
    candidates = sorted(sustained + attack, key=lambda event: event["start"])
    starts = [event["start"] for event in candidates]
    sustained_ids = {id(event) for event in sustained}

    def sounding_with(event: dict) -> list[dict]:
        return [other for other in candidates[:bisect_left(starts, event["end"])] if other["end"] > event["start"]]

    def is_new_overtone(event: dict) -> bool:
        sounding = sounding_with(event)
        if any(other["pitch"] == event["pitch"] and id(other) in sustained_ids for other in sounding):
            return False
        return any(event["pitch"] - other["pitch"] in OVERTONE_SEMITONES and other["amplitude"] > event["amplitude"]
                   for other in sounding)

    return join_overlapping_events(sustained + [event for event in attack if not is_new_overtone(event)])


def join_overlapping_events(events: list[dict]) -> list[dict]:
    """Une los eventos de la misma altura que se pisan (`pitch`, `start`, `end`, `amplitude`): uno solo, del primer
    inicio al último final, con la intensidad mayor. Los que solo se tocan en un borde quedan separados. Ordenados por
    inicio y altura."""
    joined: list[dict] = []
    for event in sorted(events, key=lambda event: (event["pitch"], event["start"])):
        previous = joined[-1] if joined else None
        if previous is not None and previous["pitch"] == event["pitch"] and event["start"] < previous["end"]:
            previous["end"] = max(previous["end"], event["end"])
            previous["amplitude"] = max(previous["amplitude"], event["amplitude"])
        else:
            joined.append(dict(event))
    return sorted(joined, key=lambda event: (event["start"], event["pitch"]))
