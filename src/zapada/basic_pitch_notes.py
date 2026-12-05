"""Cómo pasan a notas las salidas de Basic Pitch (TRN-02): umbrales, las 2 pasadas y la unión de sus eventos.

Basic Pitch da por cuadro la probabilidad de inicio de nota y la de nota sonando; su función
`model_output_to_notes` abre una nota donde el inicio pasa `ONSET_THRESHOLD` y la sigue mientras la nota pase el
umbral de cuadro; con `melodia_trick` arma además notas sin ataque desde los cuadros que pasan ese umbral. Acá van 2
pasadas sobre la misma salida del modelo (ver docs/app.md, "Cobertura de las notas de Basic Pitch"):

1. La de siempre: umbral de cuadro 0,3 con melodia (las notas sostenidas que no tienen un ataque claro).
2. La de los ataques: las notas que abre un ataque siguen mientras el cuadro pase 0,15, sin melodia. En una pista
   separada los golpes cortos (el órgano en contratiempo de BAND, las voces de los coros) tienen el ataque claro pero
   la nota repartida entre los sonidos del acorde, de 0,2 a 0,4, y con 0,3 se cortaban antes de durar 80 ms.
   Melodia con 0,15 armaba notas en silencio: por eso esta pasada va sin melodia.

Las 2 dan eventos de la misma nota, que se unen por altura: los que se pisan quedan en uno, del primer inicio al
último final, con la intensidad mayor.

Solo usa Python: lo importa el entorno de engines/pitch y lo prueba el entorno raíz.
"""
from __future__ import annotations

# Umbrales y largo mínimo de nota (los de Basic Pitch por omisión salvo el largo: 80 ms en lugar de 128 ms, para no
# perder las corcheas rápidas del bajo).
ONSET_THRESHOLD = 0.5
FRAME_THRESHOLD = 0.3
ATTACK_FRAME_THRESHOLD = 0.15
MIN_NOTE_SECONDS = 0.08
# Las pasadas: (umbral de cuadro, con melodia).
NOTE_PASSES = ((FRAME_THRESHOLD, True), (ATTACK_FRAME_THRESHOLD, False))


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
