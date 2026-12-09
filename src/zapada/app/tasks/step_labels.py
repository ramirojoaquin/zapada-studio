"""Textos de los pasos: los ids estables del protocolo de progreso y del pipeline se traducen acá con tr(), y el
avance (bytes, segundos, cuadros, segmentos) se formatea en el idioma de la interfaz. El CLI nunca manda prosa."""
from __future__ import annotations

import math

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication

from zapada.app.ui.data_names import head_name, instrument_name
from zapada.app.ui.track_visuals import track_label
from zapada.transcription.track_notes import UNIT_SEPARATOR, is_curated_unit, track_argument

STAGE_LABELS = {
    "fetch": QT_TRANSLATE_NOOP("Pipeline", "Import"),
    "detect-mode": QT_TRANSLATE_NOOP("Pipeline", "Detect the kind of work"),
    "separate-stems": QT_TRANSLATE_NOOP("Pipeline", "Separate instruments"),
    "transcribe-audio": QT_TRANSLATE_NOOP("Pipeline", "Transcribe audio"),
    "transcribe-piano-stem": QT_TRANSLATE_NOOP("Pipeline", "Transcribe the separated piano"),
    "analyze": QT_TRANSLATE_NOOP("Pipeline", "Analyze spectrogram"),
    "chords": QT_TRANSLATE_NOOP("Pipeline", "Read the chords from the audio"),
    "structure": QT_TRANSLATE_NOOP("Pipeline", "Find the song sections"),
    "score": QT_TRANSLATE_NOOP("Pipeline", "Generate score"),
    "import-score": QT_TRANSLATE_NOOP("Pipeline", "Import score"),
    "separate-vocals": QT_TRANSLATE_NOOP("Pipeline", "Separate the lead and backing vocals"),
    "lyrics": QT_TRANSLATE_NOOP("Pipeline", "Transcribe the lyrics"),
    "separate-drums": QT_TRANSLATE_NOOP("Pipeline", "Separate the drum kit"),
    "mix-proxy": QT_TRANSLATE_NOOP("Pipeline", "Optimize the mix"),
    "separate-others": QT_TRANSLATE_NOOP("Pipeline", "Separate the other instruments"),
    "transcribe-track": QT_TRANSLATE_NOOP("Pipeline", "Transcribe a part"),
    "transcribe-tracks": QT_TRANSLATE_NOOP("Pipeline", "Transcribe the notes"),
    "export-video": QT_TRANSLATE_NOOP("Pipeline", "Export video"),
    "export-audio": QT_TRANSLATE_NOOP("Pipeline", "Export audio"),
    "clean-audio": QT_TRANSLATE_NOOP("Pipeline", "Clean the audio"),
    "export-work": QT_TRANSLATE_NOOP("Pipeline", "Export the work"),
}

# Nombre corto de lo que hace un trabajo en curso, en gerundio, para el indicador de la barra superior.
ACTIVE_STAGE_LABELS = {
    "fetch": QT_TRANSLATE_NOOP("ActiveJobs", "Importing"),
    "detect-mode": QT_TRANSLATE_NOOP("ActiveJobs", "Detecting the kind of work"),
    "separate-stems": QT_TRANSLATE_NOOP("ActiveJobs", "Separating instruments"),
    "transcribe-audio": QT_TRANSLATE_NOOP("ActiveJobs", "Transcribing audio"),
    "transcribe-piano-stem": QT_TRANSLATE_NOOP("ActiveJobs", "Transcribing the piano"),
    "analyze": QT_TRANSLATE_NOOP("ActiveJobs", "Analyzing the spectrogram"),
    "chords": QT_TRANSLATE_NOOP("ActiveJobs", "Reading the chords"),
    "structure": QT_TRANSLATE_NOOP("ActiveJobs", "Finding the song sections"),
    "score": QT_TRANSLATE_NOOP("ActiveJobs", "Generating the score"),
    "import-score": QT_TRANSLATE_NOOP("ActiveJobs", "Importing the score"),
    "separate-vocals": QT_TRANSLATE_NOOP("ActiveJobs", "Separating the vocals"),
    "lyrics": QT_TRANSLATE_NOOP("ActiveJobs", "Transcribing the lyrics"),
    "separate-drums": QT_TRANSLATE_NOOP("ActiveJobs", "Separating the drum kit"),
    "mix-proxy": QT_TRANSLATE_NOOP("ActiveJobs", "Optimizing the mix"),
    "separate-others": QT_TRANSLATE_NOOP("ActiveJobs", "Separating the other instruments"),
    "transcribe-tracks": QT_TRANSLATE_NOOP("ActiveJobs", "Transcribing the notes"),
    "export-video": QT_TRANSLATE_NOOP("ActiveJobs", "Exporting the video"),
    "export-audio": QT_TRANSLATE_NOOP("ActiveJobs", "Exporting the audio"),
    "clean-audio": QT_TRANSLATE_NOOP("ActiveJobs", "Cleaning the audio"),
    "export-work": QT_TRANSLATE_NOOP("ActiveJobs", "Exporting the work"),
}

STEP_LABELS = {
    "metadata": QT_TRANSLATE_NOOP("Steps", "Read the video information"),
    "download-video": QT_TRANSLATE_NOOP("Steps", "Download the video"),
    "download-audio": QT_TRANSLATE_NOOP("Steps", "Download the audio"),
    "merge": QT_TRANSLATE_NOOP("Steps", "Merge video and audio"),
    "probe-source": QT_TRANSLATE_NOOP("Steps", "Read the file"),
    "copy-source": QT_TRANSLATE_NOOP("Steps", "Copy the file into the work"),
    "read-midi": QT_TRANSLATE_NOOP("Steps", "Read the MIDI notes"),
    "write-dawproject": QT_TRANSLATE_NOOP("Steps", "Write the DAWproject"),
    "write-package": QT_TRANSLATE_NOOP("Steps", "Write the work package"),
    "render-midi": QT_TRANSLATE_NOOP("Steps", "Render the MIDI to audio"),
    "read-spotify": QT_TRANSLATE_NOOP("Steps", "Read the Spotify track"),
    "find-youtube": QT_TRANSLATE_NOOP("Steps", "Find the song on YouTube"),
    "remux": QT_TRANSLATE_NOOP("Steps", "Copy the video into the work"),
    "proxy": QT_TRANSLATE_NOOP("Steps", "Create the playback proxy"),
    "audio-wav": QT_TRANSLATE_NOOP("Steps", "Extract the audio"),
    "thumbnail": QT_TRANSLATE_NOOP("Steps", "Make the thumbnail"),
    "work-file": QT_TRANSLATE_NOOP("Steps", "Save the work file"),
    "load-model": QT_TRANSLATE_NOOP("Steps", "Load the model"),
    "read-audio": QT_TRANSLATE_NOOP("Steps", "Read the audio"),
    "transcribe": QT_TRANSLATE_NOOP("Steps", "Transcribe the notes"),
    "write-notes": QT_TRANSLATE_NOOP("Steps", "Save the notes"),
    "write-midi": QT_TRANSLATE_NOOP("Steps", "Save the MIDI"),
    "cqt": QT_TRANSLATE_NOOP("Steps", "Compute the spectrogram"),
    "write-tiles": QT_TRANSLATE_NOOP("Steps", "Save the spectrogram tiles"),
    "read-notes": QT_TRANSLATE_NOOP("Steps", "Read the notes"),
    "tempo-map": QT_TRANSLATE_NOOP("Steps", "Build the tempo map"),
    "quantize": QT_TRANSLATE_NOOP("Steps", "Quantize the notes"),
    "build-score": QT_TRANSLATE_NOOP("Steps", "Build the score"),
    "write-musicxml": QT_TRANSLATE_NOOP("Steps", "Save the MusicXML"),
    "engrave": QT_TRANSLATE_NOOP("Steps", "Engrave the PDF (MuseScore)"),
    "audiveris": QT_TRANSLATE_NOOP("Steps", "Read the score (Audiveris)"),
    "extract": QT_TRANSLATE_NOOP("Steps", "Extract the MusicXML"),
    "repair": QT_TRANSLATE_NOOP("Steps", "Repair the MusicXML"),
    "convert-score": QT_TRANSLATE_NOOP("Steps", "Convert the score to MusicXML"),
    "listen": QT_TRANSLATE_NOOP("Steps", "Listen to the audio"),
    "check-stems": QT_TRANSLATE_NOOP("Steps", "Check the piano in a short excerpt"),
    "decide": QT_TRANSLATE_NOOP("Steps", "Decide the kind of work"),
    "check-memory": QT_TRANSLATE_NOOP("Steps", "Check the graphics memory"),
    "separate-mix": QT_TRANSLATE_NOOP("Steps", "Separate the instruments"),
    "separate-vocals": QT_TRANSLATE_NOOP("Steps", "Separate the lead and backing vocals"),
    "separate-drums": QT_TRANSLATE_NOOP("Steps", "Separate the drum kit"),
    "write-stems": QT_TRANSLATE_NOOP("Steps", "Save the stems"),
    "download-model": QT_TRANSLATE_NOOP("Steps", "Download the model (first time only)"),
    "separate-others": QT_TRANSLATE_NOOP("Steps", "Separate the instruments in \"other\""),
    "write-curation": QT_TRANSLATE_NOOP("Steps", "Sort and save the found instruments"),
    "load-models": QT_TRANSLATE_NOOP("Steps", "Load the lyrics models"),
    "transcribe-vocals": QT_TRANSLATE_NOOP("Steps", "Transcribe the vocals"),
    "align-words": QT_TRANSLATE_NOOP("Steps", "Align the words and syllables"),
    "write-lyrics": QT_TRANSLATE_NOOP("Steps", "Write the lyrics file"),
    "render-mix": QT_TRANSLATE_NOOP("Steps", "Render the mix"),
    "check-track": QT_TRANSLATE_NOOP("Steps", "Check the track and the instrument"),
    "find-notes": QT_TRANSLATE_NOOP("Steps", "Find the notes"),
    "check-presence": QT_TRANSLATE_NOOP("Steps", "Drop ghost notes (silence, bleed and noise)"),
    "detect-hits": QT_TRANSLATE_NOOP("Steps", "Detect the drum hits"),
    "prepare-export": QT_TRANSLATE_NOOP("Steps", "Prepare the viewers and the encoder"),
    "render-audio": QT_TRANSLATE_NOOP("Steps", "Render the audio of the video"),
    "write-audio": QT_TRANSLATE_NOOP("Steps", "Write the audio files"),
    "render-frames": QT_TRANSLATE_NOOP("Steps", "Draw and encode the frames"),
    "mux-video": QT_TRANSLATE_NOOP("Steps", "Join the image and the audio"),
    "chroma": QT_TRANSLATE_NOOP("Steps", "Read the harmony (NNLS Chroma)"),
    "chords": QT_TRANSLATE_NOOP("Steps", "Choose the chords"),
    "features": QT_TRANSLATE_NOOP("Steps", "Measure the sound of each bar"),
    "boundaries": QT_TRANSLATE_NOOP("Steps", "Find where the sections change"),
    "labels": QT_TRANSLATE_NOOP("Steps", "Name the sections by their repetitions"),
}

# Filas que ve el usuario: los grupos de pasos que declara cada CLI en su plan (docs/formats.md, campo `group`).
GROUP_LABELS = {
    "download": QT_TRANSLATE_NOOP("Groups", "Download"),
    "read-file": QT_TRANSLATE_NOOP("Groups", "Read the file"),
    "read-score": QT_TRANSLATE_NOOP("Groups", "Read the score"),
    "prepare-video": QT_TRANSLATE_NOOP("Groups", "Prepare video"),
    "transcribe-audio": QT_TRANSLATE_NOOP("Groups", "Transcribe audio"),
    "analyze": QT_TRANSLATE_NOOP("Groups", "Analyze spectrogram"),
    "chords": QT_TRANSLATE_NOOP("Groups", "Read the chords from the audio"),
    "structure": QT_TRANSLATE_NOOP("Groups", "Find the song sections"),
    "detect-mode": QT_TRANSLATE_NOOP("Groups", "Detect the kind of work"),
    "separate-stems": QT_TRANSLATE_NOOP("Groups", "Separate instruments"),
    "transcribe-piano-stem": QT_TRANSLATE_NOOP("Groups", "Transcribe the separated piano"),
    "separate-vocals": QT_TRANSLATE_NOOP("Groups", "Separate the lead and backing vocals"),
    "lyrics": QT_TRANSLATE_NOOP("Groups", "Transcribe the lyrics"),
    "separate-drums": QT_TRANSLATE_NOOP("Groups", "Separate the drum kit"),
    "separate-others": QT_TRANSLATE_NOOP("Groups", "Separate the other instruments"),
    "transcribe-track": QT_TRANSLATE_NOOP("Groups", "Transcribe a part"),
    "transcribe-tracks": QT_TRANSLATE_NOOP("Groups", "Transcribe the notes"),
}
# Grupos de transcribe-tracks: uno por parte (`track:bass`), con sus pasos prefijados por la parte (`bass:transcribe`).
PART_GROUP_PREFIX = "track:"
PART_STEP_SEPARATOR = ":"
# Motores de notas que nombra el evento subject (docs/formats.md): nombres propios, salvo los golpes de batería.
ENGINE_NAMES = {"transkun": "Transkun", "swift-f0": "SwiftF0", "basic-pitch": "Basic Pitch", "yourmt3": "YourMT3"}
DRUM_HITS_ENGINE = "drum-hits"

# Títulos de los grupos de pasos (dicen lo que hizo el usuario): se guardan en inglés y se traducen al mostrarlos, así siguen el idioma vigente.
REMAINING_STEPS_LABEL = QT_TRANSLATE_NOOP("PipelineRunner", "Complete missing steps")
IMPORT_WORK_LABEL = QT_TRANSLATE_NOOP("PipelineRunner", "Import work")
SEPARATE_STEMS_LABEL = QT_TRANSLATE_NOOP("PipelineRunner", "Separate instruments")
GENERATE_SCORE_LABEL = QT_TRANSLATE_NOOP("PipelineRunner", "Generate score")

BYTE_UNITS = ((1 << 30, "GB"), (1 << 20, "MB"), (1 << 10, "KB"))


def stage_label(stage: str) -> str:
    return QCoreApplication.translate("Pipeline", STAGE_LABELS[stage]) if stage in STAGE_LABELS else stage


def active_job_name(stage: str, arguments: list[str], fallback: str) -> str:
    """El nombre corto de un trabajo en curso ("Transcribing Winds"); un paso sin gerundio propio usa `fallback`, la
    etiqueta con la que se encoló."""
    if stage == "transcribe-track":
        track = track_argument(arguments)
        if track:
            return QCoreApplication.translate("ActiveJobs", "Transcribing {part}").format(part=part_label(track, {}))
    if stage in ACTIVE_STAGE_LABELS:
        return QCoreApplication.translate("ActiveJobs", ACTIVE_STAGE_LABELS[stage])
    return fallback


def group_label(group: str, subject: dict | None = None) -> str:
    """Fila de un grupo de pasos; un paso sin grupo (es su propio grupo) lleva su etiqueta de paso, y el grupo de una
    parte de transcribe-tracks, el nombre de la parte (con `subject`, el evento que dice qué instrumento lee)."""
    if group.startswith(PART_GROUP_PREFIX):
        return part_label(group.removeprefix(PART_GROUP_PREFIX), subject or {})
    return QCoreApplication.translate("Groups", GROUP_LABELS[group]) if group in GROUP_LABELS else step_label(group)


def part_label(key: str, subject: dict) -> str:
    """Una pista de stems.json por su nombre ("Bajo"); una unidad curada ("other/saxophone"), por el instrumento que
    lee según su subject, o por su cabeza si todavía no llegó."""
    if not is_curated_unit(key):
        return track_label(key)
    items = subject.get("items") or []
    if subject.get("kind") == "instrument" and items:
        return instrument_name(items[0])
    return head_name(key.rsplit(UNIT_SEPARATOR, 1)[1])


def format_subject(subject: dict) -> str:
    """El evento subject de un paso en palabras: las pistas que saca ("Voz principal, Coros"), las cabezas de la
    pasada ("Órgano, Violín (pasada 2 de 7)") o el instrumento y el motor que lo lee ("Bajo de 4 cuerdas · SwiftF0")."""
    kind, items = subject.get("kind"), subject.get("items") or []
    if kind == "tracks":
        return ", ".join(track_label(item) for item in items)
    if kind == "heads":
        names = ", ".join(head_name(item) for item in items)
        if subject.get("pass") is None or subject.get("passes") is None:
            return names
        return translate("Jobs", "{names} (pass {pass_number} of {passes})").format(
            names=names, pass_number=subject["pass"], passes=subject["passes"])
    if kind == "instrument" and items:
        engine = engine_name(subject.get("engine", ""))
        return "  ·  ".join(part for part in (instrument_name(items[0]), engine) if part)
    return ""


def engine_name(engine: str) -> str:
    if engine == DRUM_HITS_ENGINE:
        return translate("Jobs", "drum hits")
    return ENGINE_NAMES.get(engine, engine)


def stage_row_label(stage: str) -> str:
    """Fila de un paso del pipeline que todavía no mandó su plan: el grupo que lleva su nombre, o el del paso."""
    return group_label(stage) if stage in GROUP_LABELS else stage_label(stage)


def task_heading(stage: str, is_redo: bool) -> str:
    """Título del diálogo de progreso de un paso suelto: lo que el usuario acaba de pedir."""
    if is_redo:
        return translate("TaskProgress", "Redoing: {step}").format(step=stage_label(stage))
    if stage == "score":
        return translate("TaskProgress", "Generating score")
    if stage == "import-score":
        return translate("TaskProgress", "Importing score")
    return translate("TaskProgress", "Running: {step}").format(step=stage_label(stage))


def step_label(step: str) -> str:
    """Etiqueta traducida de un paso del protocolo; el de una parte (`bass:transcribe`) lleva la de su paso, y un id
    que la app no conoce se muestra tal cual."""
    if step not in STEP_LABELS and PART_STEP_SEPARATOR in step:
        step = step.rsplit(PART_STEP_SEPARATOR, 1)[1]
    return QCoreApplication.translate("Steps", STEP_LABELS[step]) if step in STEP_LABELS else step


def format_clock(seconds: float) -> str:
    """1:05, 12:40 o 1:02:03 (cifras, sin unidades: va con fuente tabular)."""
    whole = max(0, round(seconds))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def format_bytes(count: float, scale: tuple[int, str] | None = None) -> str:
    divisor, name = scale or byte_scale(count)
    return f"{count / divisor:.1f} {name}" if divisor > 1 else f"{count:.0f} B"


def byte_scale(count: float) -> tuple[int, str]:
    return next(((divisor, name) for divisor, name in BYTE_UNITS if count >= divisor), (1, "B"))


def translate(context: str, text: str) -> str:
    """QCoreApplication.translate abreviado: lupdate extrae las llamadas translate("Contexto", "texto")."""
    return QCoreApplication.translate(context, text)


def format_progress_detail(done: float | None, total: float | None, unit: str, rate: float | None,
                           is_running: bool) -> str:
    """'123.4 / 456.0 MB · 8.2 MB/s', '1:23 / 4:56 · 12.0x', 'Frame 1200 of 17000 · 310 fps', 'Segment 3 of 40'."""
    if done is None:
        return ""
    if unit == "bytes":
        scale = byte_scale(total or done)
        amount = format_bytes(done, scale) if total is None else (
            f"{format_bytes(done, scale).split()[0]} / {format_bytes(total, scale)}")
        speed = f"  ·  {format_bytes(rate)}/s" if rate and is_running else ""
        return amount + speed
    if unit == "seconds":
        amount = format_clock(done) if total is None else f"{format_clock(done)} / {format_clock(total)}"
        speed = f"  ·  {rate:.1f}×" if rate and is_running else ""
        return amount + speed
    counted = int(done)
    if unit == "sheets" and is_running and total is not None:
        counted = min(int(total), math.floor(done) + 1)
    totals = "" if total is None else str(int(total))
    templates = {
        "frames": (QT_TRANSLATE_NOOP("Jobs", "Frame {done} of {total}"), QT_TRANSLATE_NOOP("Jobs", "Frame {done}")),
        "segments": (QT_TRANSLATE_NOOP("Jobs", "Segment {done} of {total}"),
                     QT_TRANSLATE_NOOP("Jobs", "Segment {done}")),
        "blocks": (QT_TRANSLATE_NOOP("Jobs", "Block {done} of {total}"), QT_TRANSLATE_NOOP("Jobs", "Block {done}")),
        "tiles": (QT_TRANSLATE_NOOP("Jobs", "Tile {done} of {total}"), QT_TRANSLATE_NOOP("Jobs", "Tile {done}")),
        "sheets": (QT_TRANSLATE_NOOP("Jobs", "Sheet {done} of {total}"), QT_TRANSLATE_NOOP("Jobs", "Sheet {done}")),
        "tracks": (QT_TRANSLATE_NOOP("Jobs", "Track {done} of {total}"), QT_TRANSLATE_NOOP("Jobs", "Track {done}")),
    }
    with_total, without_total = templates.get(unit, ("{done} / {total}", "{done}"))
    text = translate("Jobs", with_total if total is not None else without_total).format(done=counted, total=totals)
    if unit == "frames" and rate and is_running:
        text += "  ·  " + translate("Jobs", "{rate} fps").format(rate=f"{rate:.0f}")
    return text


def format_device(device: str) -> str:
    """Con qué procesador corre un paso, para el detalle junto al avance; vacío si el paso no lo informó."""
    if device == "gpu":
        return translate("Jobs", "on GPU")
    if device == "cpu":
        return translate("Jobs", "on CPU (slower)")
    return ""


def format_remaining(seconds: float | None) -> str:
    if seconds is None:
        return ""
    if seconds < 1:
        return translate("Jobs", "almost done")
    return translate("Jobs", "{time} left").format(time=format_clock(seconds))
