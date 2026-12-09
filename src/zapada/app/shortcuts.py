"""Tabla única de acciones y atajos: la usan las acciones de la ventana, la paleta de comandos, la ayuda y la
prueba contra docs/app.md. Los textos están en inglés y se traducen con el contexto "Shortcuts"."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication

EDIT = QT_TRANSLATE_NOOP("Shortcuts", "Edit")
PLAYBACK = QT_TRANSLATE_NOOP("Shortcuts", "Playback")
MARKERS = QT_TRANSLATE_NOOP("Shortcuts", "Markers and loops")
TRACKS = QT_TRANSLATE_NOOP("Shortcuts", "Tracks and Play along")
VIEW = QT_TRANSLATE_NOOP("Shortcuts", "View")
PRACTICE = QT_TRANSLATE_NOOP("Shortcuts", "Practice")
HARMONY = QT_TRANSLATE_NOOP("Shortcuts", "Harmony")
HANDS = QT_TRANSLATE_NOOP("Shortcuts", "Hands")
WORK = QT_TRANSLATE_NOOP("Shortcuts", "Work")
APP = QT_TRANSLATE_NOOP("Shortcuts", "App")


@dataclass(frozen=True)
class ShortcutSpec:
    action_id: str
    menu: str
    label: str
    keys: tuple[str, ...]
    icon: str = ""
    is_checkable: bool = False


def _spec(action_id: str, menu: str, label: str, keys: tuple[str, ...], icon: str = "",
          is_checkable: bool = False) -> ShortcutSpec:
    return ShortcutSpec(action_id, menu, label, keys, icon, is_checkable)


SHORTCUTS: tuple[ShortcutSpec, ...] = (
    _spec("undo", EDIT, QT_TRANSLATE_NOOP("Shortcuts", "Undo"), ("Ctrl+Z",), "ph.arrow-u-up-left"),
    _spec("redo", EDIT, QT_TRANSLATE_NOOP("Shortcuts", "Redo"), ("Ctrl+Shift+Z", "Ctrl+Y"), "ph.arrow-u-up-right"),
    _spec("play_pause", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Play / pause"), ("Space",), "ph.play-fill"),
    _spec("seek_back_5", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Back 5 s"), ("Left",), "ph.arrow-counter-clockwise"),
    _spec("seek_forward_5", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Forward 5 s"), ("Right",), "ph.arrow-clockwise"),
    _spec("seek_back_1", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Back 1 s"), ("Shift+Left",), "ph.caret-double-left"),
    _spec("seek_forward_1", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Forward 1 s"), ("Shift+Right",), "ph.caret-double-right"),
    _spec("seek_back_30", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Back 30 s"), ("Ctrl+Left",), "ph.rewind"),
    _spec("seek_forward_30", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Forward 30 s"), ("Ctrl+Right",), "ph.fast-forward"),
    _spec("frame_back", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Previous frame"), (",",), "ph.caret-left"),
    _spec("frame_forward", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Next frame"), (".",), "ph.caret-right"),
    _spec("speed_down", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Speed down 5%"), ("[",), "ph.minus"),
    _spec("speed_up", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Speed up 5%"), ("]",), "ph.plus"),
    _spec("speed_reset", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Speed 100%"), ("\\",), "ph.gauge"),
    _spec("transpose_up", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Transpose up a semitone"), ("Up",), "ph.plus"),
    _spec("transpose_down", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Transpose down a semitone"), ("Down",),
          "ph.minus"),
    _spec("transpose_reset", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Remove transposition"), ("Ctrl+0",), "ph.music-note-simple"),
    _spec("fine_tuning_reset", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Reset fine tuning"), ("Ctrl+Shift+0",),
          "ph.sliders-horizontal"),
    _spec("go_start", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Go to start"), ("Home",), "ph.skip-back"),
    _spec("go_end", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Go to end"), ("End",), "ph.skip-forward"),
    _spec("cycle_listening", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Listen: original, MIDI, both"), ("A",),
          "ph.headphones"),
    _spec("toggle_mute", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Mute or unmute"), ("Ctrl+M",), "ph.speaker-x"),
    _spec("add_marker", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Add marker here"), ("M",), "ph.bookmark-simple"),
    _spec("add_marker_named", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Add named marker"), ("Shift+M",),
          "ph.pencil-simple"),
    _spec("add_annotation", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Add an annotation here"), ("Ctrl+Shift+M",), "ph.note-pencil"),
    _spec("add_downbeat", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Mark the first beat of a bar"), ("B",), "ph.flag"),
    _spec("undo_downbeat", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Undo the last marked bar"), ("Shift+B",), "ph.arrow-u-up-left"),
    _spec("clear_downbeats", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Clear all marked bars"), ("Ctrl+Shift+B",),
          "ph.trash"),
    _spec("previous_marker", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Previous marker"), ("PgUp",), "ph.arrow-line-left"),
    _spec("next_marker", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Next marker"), ("PgDown",), "ph.arrow-line-right"),
    _spec("cycle_loop", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Loop: set A, set B, clear"), ("L",), "ph.repeat"),
    _spec("save_loop", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Save the current loop with a name"), ("Shift+L",),
          "ph.floppy-disk"),
    _spec("clear_loop", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Clear the current loop"), ("Ctrl+L",), "ph.x"),
    _spec("toggle_click", PRACTICE, QT_TRANSLATE_NOOP("Shortcuts", "Metronome: on or off"), ("Shift+K",), "ph.music-notes"),
    _spec("cycle_count_in", PRACTICE, QT_TRANSLATE_NOOP("Shortcuts", "Count-in: none, 1 or 2 bars"), ("Ctrl+Shift+K",), "ph.timer"),
    _spec("toggle_practice", PRACTICE, QT_TRANSLATE_NOOP("Shortcuts", "Start or stop progressive practice"), ("P",),
          "ph.barbell"),
    _spec("toggle_wait_mode", PRACTICE, QT_TRANSLATE_NOOP("Shortcuts", "Start or stop wait mode"), ("W",),
          "ph.keyboard"),
    _spec("toggle_wait_microphone", PRACTICE, QT_TRANSLATE_NOOP("Shortcuts", "Wait mode with the microphone: on or off"),
          (), "ph.microphone", True),
    _spec("toggle_my_voice", PRACTICE, QT_TRANSLATE_NOOP("Shortcuts", "My voice: on or off"),
          (), "ph.microphone", True),
    _spec("toggle_key_lights", PRACTICE, QT_TRANSLATE_NOOP("Shortcuts", "Light the keys: on or off"), (),
          "ph.lightbulb", True),
    _spec("toggle_take_recording", PRACTICE, QT_TRANSLATE_NOOP("Shortcuts", "Record a take: start or stop"),
          ("Ctrl+R",), "ph.record", True),
    _spec("show_tuner", PRACTICE, QT_TRANSLATE_NOOP("Shortcuts", "Tuner"), ("Ctrl+T",), "ph.microphone"),
    _spec("calibrate_input_latency", PRACTICE, QT_TRANSLATE_NOOP("Shortcuts", "Calibrate the input latency"), (),
          "ph.timer"),
    _spec("calibrate_input_latency_by_tapping", PRACTICE,
          QT_TRANSLATE_NOOP("Shortcuts", "Calibrate the input latency by tapping"), (), "ph.hand-pointing"),
    _spec("toggle_play_along", TRACKS, QT_TRANSLATE_NOOP("Shortcuts", "Play along: on or off"), ("Y",), "ph.hand",
          True),
    _spec("show_play_along", TRACKS, QT_TRANSLATE_NOOP("Shortcuts", "Choose my part for Play along"), (),
          "ph.user-focus"),
    _spec("mix_all", TRACKS, QT_TRANSLATE_NOOP("Shortcuts", "Mix: all tracks"), (), "ph.speaker-high", True),
    _spec("mix_without_my_part", TRACKS, QT_TRANSLATE_NOOP("Shortcuts", "Mix: without my part"), (),
          "ph.speaker-simple-slash", True),
    _spec("mix_only_my_part", TRACKS, QT_TRANSLATE_NOOP("Shortcuts", "Mix: only my part"), (),
          "ph.speaker-simple-high", True),
    _spec("optimize_mix", TRACKS, QT_TRANSLATE_NOOP("Shortcuts", "Optimize the mix"), (), "ph.lightning"),
    _spec("undo_mix", TRACKS, QT_TRANSLATE_NOOP("Shortcuts", "Undo the last mixer change"), (), "ph.arrow-u-up-left"),
    _spec("redo_mix", TRACKS, QT_TRANSLATE_NOOP("Shortcuts", "Redo the mixer change"), (), "ph.arrow-u-up-right"),
    _spec("toggle_video", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Show or hide the video"), ("Ctrl+1",),
          "ph.monitor-play", True),
    _spec("toggle_keyboard", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Show or hide the keyboard"), ("Ctrl+2",),
          "painted.keyboard", True),
    _spec("toggle_roll", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Show or hide the notes"), ("Ctrl+3",),
          "painted.roll", True),
    _spec("toggle_score", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Show or hide the staff"), ("Ctrl+5",),
          "ph.music-notes-simple", True),
    _spec("toggle_fingering", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Fingers on the piano: on or off"), (),
          "ph.hand-pointing", True),
    _spec("choose_viewer", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Choose the viewer"), ("Ctrl+6",), "ph.squares-four"),
    _spec("toggle_split", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Split the stage in 2 viewers"), ("Ctrl+7",), "ph.rows",
          True),
    _spec("choose_part", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Choose the part to see"), ("Ctrl+8",),
          "ph.music-notes"),
    _spec("back_to_my_part", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Back to my part"), (), "ph.user-focus"),
    _spec("show_all_parts", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Multitrack: back to all the parts"),
          ("Ctrl+Shift+8",), "ph.stack"),
    _spec("open_selected_part", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Multitrack: open the selected part"),
          ("Ctrl+Shift+9",), "ph.arrow-square-out"),
    _spec("toggle_follow_playhead", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Multitrack: follow the playhead"), (),
          "ph.crosshair", True),
    _spec("toggle_mixer", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Show or hide the mixer"), ("Ctrl+Alt+M",),
          "ph.faders", True),
    _spec("toggle_mixer_maximized", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Mixer: maximize or restore"), (),
          "ph.arrows-out-simple", True),
    _spec("show_whole_work", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Multitrack: see the whole work"), (),
          "ph.arrows-out-line-horizontal"),
    _spec("toggle_compact_strings", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Compact string viewers: only the neck"),
          (), "ph.arrows-in"),
    _spec("note_sensitivity_up", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Part notes: more sensitive (more notes)"), (),
          "ph.plus-circle"),
    _spec("note_sensitivity_down", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Part notes: stricter (fewer notes)"), (),
          "ph.minus-circle"),
    _spec("note_sensitivity_reset", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Part notes: default sensitivity"), (),
          "ph.arrow-counter-clockwise"),
    _spec("choose_note_engine", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Part notes: choose the engine"), (), "ph.cpu"),
    _spec("toggle_karaoke", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Show or hide the karaoke"), ("Ctrl+9",), "ph.text-aa",
          True),
    _spec("voice_mode_roll", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Voice viewer: roll with keyboard"), (),
          "ph.keyboard", True),
    _spec("voice_mode_karaoke", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Voice viewer: karaoke lyrics"), (), "ph.text-aa",
          True),
    _spec("voice_mode_both", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Voice viewer: roll and karaoke"), (), "ph.columns",
          True),
    _spec("toggle_button_rings", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Button viewers: rings over the buttons"), (),
          "ph.target", True),
    _spec("button_system_c", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Button accordion: system C"), (), "ph.grid-four",
          True),
    _spec("button_system_b", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Button accordion: system B"), (), "ph.grid-four",
          True),
    _spec("button_rows_3", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Button accordion: 3 rows"), (), "ph.rows", True),
    _spec("button_rows_5", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Button accordion: 5 rows"), (), "ph.rows", True),
    _spec("toggle_drum_kit", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Show or hide the drum kit"), (), "ph.disc",
          True),
    _spec("karaoke_settings", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Karaoke settings"), (), "ph.sliders-horizontal"),
    _spec("toggle_sidebar", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Show or hide the sidebar"), ("Ctrl+4",),
          "painted.sidebar", True),
    _spec("toggle_roll_view", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Switch notes view: scroll or falling"), ("V",),
          "painted.falling"),
    _spec("notes_mode_own", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Notes in the viewer's own representation"), (),
          "ph.music-notes", True),
    _spec("notes_mode_scroll", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Notes as a piano roll scrolling sideways"), (),
          "painted.roll", True),
    _spec("notes_mode_falling", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Notes as a piano roll falling"), (),
          "painted.falling", True),
    _spec("toggle_fullscreen", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Fullscreen"), ("F11",), "ph.corners-out", True),
    _spec("exit_fullscreen", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Exit fullscreen"), ("Esc",), "ph.corners-in"),
    _spec("cycle_keyboard_placement", VIEW,
          QT_TRANSLATE_NOOP("Shortcuts", "Fullscreen keyboard: next placement"), ("K",), "painted.keyboard"),
    _spec("keyboard_placement_hidden", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Fullscreen keyboard: hidden"), (),
          "ph.eye-slash", True),
    _spec("keyboard_placement_overlay", VIEW,
          QT_TRANSLATE_NOOP("Shortcuts", "Fullscreen keyboard: over the video keys"), (), "painted.keyboard", True),
    _spec("keyboard_placement_floating", VIEW,
          QT_TRANSLATE_NOOP("Shortcuts", "Fullscreen keyboard: separate, floating"), (), "ph.picture-in-picture",
          True),
    _spec("keyboard_placement_below", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Fullscreen keyboard: below the video"),
          (), "ph.rows", True),
    _spec("cycle_keyboard_mode", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Keyboard width: full, manual"), (),
          "ph.arrows-out-line-horizontal"),
    _spec("align_keyboard", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Align the keyboard with the video"), (),
          "ph.crosshair", True),
    _spec("reset_alignment", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Reset keyboard alignment"), (),
          "ph.arrow-counter-clockwise"),
    _spec("cycle_source", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Next note source"), ("F",), "ph.stack"),
    _spec("toggle_compare", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Compare two sources"), ("C",), "ph.square-half",
          True),
    _spec("toggle_notes", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Show or hide the notes in the roll"), ("N",),
          "ph.music-notes", True),
    _spec("toggle_spectrogram", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Show or hide the spectrogram"), ("S",),
          "ph.waves", True),
    _spec("zoom_in", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Zoom in the notes or the lanes"), ("+", "="), "ph.magnifying-glass-plus"),
    _spec("zoom_out", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Zoom out the notes or the lanes"), ("-",),
          "ph.magnifying-glass-minus"),
    _spec("show_tracks", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Open or close the Tracks panel"), ("T",), "ph.faders"),
    _spec("show_markers", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Open the Markers panel"), (), "ph.bookmarks"),
    _spec("show_annotations", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Open the Annotations panel"), (),
          "ph.note-pencil"),
    _spec("show_loops", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Open the Loops panel"), (), "ph.repeat"),
    _spec("show_practice", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Open the Practice panel"), (), "ph.barbell"),
    _spec("show_audio", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Open the Audio panel"), (), "ph.headphones"),
    _spec("show_work", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Open the Work panel"), (), "ph.sliders-horizontal"),
    _spec("toggle_jobs", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Show or hide jobs"), ("Ctrl+J",), "ph.queue",
          is_checkable=True),
    _spec("hand_left", HANDS, QT_TRANSLATE_NOOP("Shortcuts", "Move selected notes to the left hand"), ("1",),
          "ph.arrow-fat-left"),
    _spec("hand_right", HANDS, QT_TRANSLATE_NOOP("Shortcuts", "Move selected notes to the right hand"), ("2",),
          "ph.arrow-fat-right"),
    _spec("hand_swap", HANDS, QT_TRANSLATE_NOOP("Shortcuts", "Swap the hands of the selected notes"), ("X",),
          "ph.arrows-left-right"),
    _spec("undo_hands", HANDS, QT_TRANSLATE_NOOP("Shortcuts", "Undo the last hand change"), (), "ph.arrow-u-up-left"),
    _spec("redo_hands", HANDS, QT_TRANSLATE_NOOP("Shortcuts", "Redo the hand change"), (), "ph.arrow-u-up-right"),
    _spec("clear_selection", HANDS, QT_TRANSLATE_NOOP("Shortcuts", "Clear the note selection"), (), "ph.x"),
    _spec("show_chord_sheet", HARMONY, QT_TRANSLATE_NOOP("Shortcuts", "Chord sheet"), ("Ctrl+Shift+C",),
          "ph.file-text"),
    _spec("reload_sources", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Reload note sources"), ("F5",), "ph.arrows-clockwise"),
    _spec("show_library", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Back to the library"), ("Ctrl+B",), "ph.arrow-left"),
    _spec("new_from_url", WORK, QT_TRANSLATE_NOOP("Shortcuts", "New work from URL"), ("Ctrl+N",), "ph.link"),
    _spec("open_local", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Open local file"), ("Ctrl+O",), "ph.folder-open"),
    _spec("search_youtube", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Search YouTube to import"), (), "ph.magnifying-glass"),
    _spec("cancel_import_queue", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Cancel the import queue"), (), "ph.x-circle"),
    _spec("export_video", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Export video"), ("Ctrl+E",), "ph.film-strip"),
    _spec("export_audio", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Export audio"), ("Ctrl+Shift+E",), "ph.speaker-high"),
    _spec("clean_audio", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Clean the audio"), ("Ctrl+Shift+L",), "ph.eraser"),
    _spec("export_midi", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Export the MIDI of all the parts"), (), "ph.music-notes"),
    _spec("export_dawproject", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Export a DAWproject"), (), "ph.export"),
    _spec("export_package", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Export the work package"), (), "ph.package"),
    _spec("import_package", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Import a work package"), (), "ph.download-simple"),
    _spec("command_palette", APP, QT_TRANSLATE_NOOP("Shortcuts", "Command palette"), ("Ctrl+K",), "ph.command"),
    _spec("show_settings", APP, QT_TRANSLATE_NOOP("Shortcuts", "Settings"), ("Ctrl+,",), "ph.gear-six"),
    _spec("choose_library_folder", APP, QT_TRANSLATE_NOOP("Shortcuts", "Choose the library folder"), (),
          "ph.folder-open"),
    _spec("toggle_automatic_parallelism", APP, QT_TRANSLATE_NOOP("Shortcuts", "Automatic parallel jobs"), (),
          "ph.stack", is_checkable=True),
    _spec("toggle_colorblind_palette", APP, QT_TRANSLATE_NOOP("Shortcuts", "Colorblind palette"), (),
          "ph.palette", is_checkable=True),
    _spec("show_help", APP, QT_TRANSLATE_NOOP("Shortcuts", "Keyboard shortcuts"), ("F1",), "ph.keyboard"),
    _spec("show_about", APP, QT_TRANSLATE_NOOP("Shortcuts", "About Zapada Studio"), (), "ph.info"),
    _spec("report_problem", APP, QT_TRANSLATE_NOOP("Shortcuts", "Report a problem..."), (), "ph.bug"),
    _spec("quit", APP, QT_TRANSLATE_NOOP("Shortcuts", "Quit"), ("Ctrl+Q",), "ph.sign-out"),
)

SHORTCUTS_BY_ID = {spec.action_id: spec for spec in SHORTCUTS}


def translated(text: str) -> str:
    return QCoreApplication.translate("Shortcuts", text)


def display_keys(spec: ShortcutSpec) -> str:
    return QCoreApplication.translate("Shortcuts", " or ").join(spec.keys)


def tooltip_for(spec: ShortcutSpec) -> str:
    """Tooltip de un botón: la acción y su atajo, si tiene."""
    label = translated(spec.label)
    return f"{label}  ({display_keys(spec)})" if spec.keys else label
