"""Eventos crudos de YourMT3 para la etapa transcribe-track (TRN-06), sin dependencias de torch.

El modelo escribe notas con programa GM (instrumento) y velocidad, pero la velocidad que decodifica es siempre 1: no
mide intensidad. Los eventos llevan entonces una amplitud constante (AMPLITUDE) y la sensibilidad (TRN-07) sale,
igual que con Transkun, de la presencia de cada nota en el audio, no de una probabilidad del motor. La pista ya es
un instrumento separado, así que se usan todas las notas con altura, sea cual sea el programa que el modelo les
asigne; la batería que decodifica a veces sobre una pista ruidosa se descarta.
"""
from __future__ import annotations

from collections.abc import Iterable

ENGINE = "yourmt3"
# El modelo en el manifiesto de pesos (zapada/runtime/separation_models.json).
MODEL_ID = "yourmt3-moe-multi"
# El modelo (YPTF.MoE+Multi noPS) y el commit del Space de donde sale el código (vendor_yourmt3/README.md).
ENGINE_VERSION = "moe-multi-nops+space-5e66c1e"
# Mitad de la escala: la intensidad no existe en este motor, así que la app la lleva a velocidad 64 (127 por 0,5).
AMPLITUDE = 0.5


def find_events(notes: Iterable) -> list[dict]:
    """Las notas con altura de YourMT3 (objetos con onset, offset, pitch e is_drum) como eventos del contrato de los
    motores: `pitch`, `start`, `end` y `amplitude`, en orden de comienzo."""
    events = [{"pitch": int(note.pitch), "start": round(float(note.onset), 4), "end": round(float(note.offset), 4),
               "amplitude": AMPLITUDE}
              for note in notes if not note.is_drum and note.offset > note.onset]
    return sorted(events, key=lambda event: (event["start"], event["pitch"]))
