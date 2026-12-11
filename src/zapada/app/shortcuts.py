"""Single table of actions and shortcuts: used by the window actions, the command palette, the help and the test
against docs/app.md. The texts are in English and are translated with the "Shortcuts" context."""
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
    is_global: bool = False


SHORTCUTS: tuple[ShortcutSpec, ...] = (
    ShortcutSpec("undo", EDIT, QT_TRANSLATE_NOOP("Shortcuts", "Undo"), ("Ctrl+Z",), "ph.arrow-u-up-left"),
    ShortcutSpec("redo", EDIT, QT_TRANSLATE_NOOP("Shortcuts", "Redo"), ("Ctrl+Shift+Z", "Ctrl+Y"),
                 "ph.arrow-u-up-right"),
    ShortcutSpec("play_pause", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Play / pause"), ("Space",), "ph.play-fill"),
    ShortcutSpec("seek_back_5", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Back 5 s"), ("Left",),
                 "ph.arrow-counter-clockwise"),
    ShortcutSpec("seek_forward_5", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Forward 5 s"), ("Right",),
                 "ph.arrow-clockwise"),
    ShortcutSpec("seek_back_1", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Back 1 s"), ("Shift+Left",),
                 "ph.caret-double-left"),
    ShortcutSpec("seek_forward_1", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Forward 1 s"), ("Shift+Right",),
                 "ph.caret-double-right"),
    ShortcutSpec("seek_back_30", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Back 30 s"), ("Ctrl+Left",), "ph.rewind"),
    ShortcutSpec("seek_forward_30", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Forward 30 s"), ("Ctrl+Right",),
                 "ph.fast-forward"),
    ShortcutSpec("frame_back", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Previous frame"), (",",), "ph.caret-left"),
    ShortcutSpec("frame_forward", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Next frame"), (".",), "ph.caret-right"),
    ShortcutSpec("speed_down", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Speed down 5%"), ("[",), "ph.minus"),
    ShortcutSpec("speed_up", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Speed up 5%"), ("]",), "ph.plus"),
    ShortcutSpec("speed_reset", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Speed 100%"), ("\\",), "ph.gauge"),
    ShortcutSpec("transpose_up", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Transpose up a semitone"), ("Up",),
                 "ph.plus"),
    ShortcutSpec("transpose_down", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Transpose down a semitone"), ("Down",),
          "ph.minus"),
    ShortcutSpec("transpose_reset", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Remove transposition"), ("Ctrl+0",),
                 "ph.music-note-simple"),
    ShortcutSpec("fine_tuning_reset", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Reset fine tuning"), ("Ctrl+Shift+0",),
          "ph.sliders-horizontal"),
    ShortcutSpec("go_start", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Go to start"), ("Home",), "ph.skip-back"),
    ShortcutSpec("go_end", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Go to end"), ("End",), "ph.skip-forward"),
    ShortcutSpec("cycle_listening", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Listen: original, MIDI, both"), ("A",),
          "ph.headphones"),
    ShortcutSpec("toggle_mute", PLAYBACK, QT_TRANSLATE_NOOP("Shortcuts", "Mute or unmute"), ("Ctrl+M",),
                 "ph.speaker-x"),
    ShortcutSpec("add_marker", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Add marker here"), ("M",),
                 "ph.bookmark-simple"),
    ShortcutSpec("add_marker_named", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Add named marker"), ("Shift+M",),
          "ph.pencil-simple"),
    ShortcutSpec("add_annotation", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Add an annotation here"), ("Ctrl+Shift+M",),
                 "ph.note-pencil"),
    ShortcutSpec("add_downbeat", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Mark the first beat of a bar"), ("B",),
                 "ph.flag"),
    ShortcutSpec("undo_downbeat", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Undo the last marked bar"), ("Shift+B",),
                 "ph.arrow-u-up-left"),
    ShortcutSpec("clear_downbeats", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Clear all marked bars"), ("Ctrl+Shift+B",),
          "ph.trash"),
    ShortcutSpec("tap_next_measure", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Mark the next measure of the score sync"),
                 ("D",), "ph.arrows-left-right"),
    ShortcutSpec("previous_marker", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Previous marker"), ("PgUp",),
                 "ph.arrow-line-left"),
    ShortcutSpec("next_marker", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Next marker"), ("PgDown",),
                 "ph.arrow-line-right"),
    ShortcutSpec("cycle_loop", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Loop: set A, set B, clear"), ("L",),
                 "ph.repeat"),
    ShortcutSpec("save_loop", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Save the current loop with a name"),
                 ("Shift+L",),
          "ph.floppy-disk"),
    ShortcutSpec("clear_loop", MARKERS, QT_TRANSLATE_NOOP("Shortcuts", "Clear the current loop"), ("Ctrl+L",), "ph.x"),
    ShortcutSpec("toggle_click", PRACTICE, QT_TRANSLATE_NOOP("Shortcuts", "Metronome: on or off"), ("Shift+K",),
                 "ph.music-notes"),
    ShortcutSpec("cycle_count_in", PRACTICE, QT_TRANSLATE_NOOP("Shortcuts", "Count-in: none, 1 or 2 bars"),
                 ("Ctrl+Shift+K",), "ph.timer"),
    ShortcutSpec("toggle_practice", PRACTICE, QT_TRANSLATE_NOOP("Shortcuts", "Start or stop progressive practice"),
                 ("P",),
          "ph.barbell"),
    ShortcutSpec("toggle_wait_mode", PRACTICE, QT_TRANSLATE_NOOP("Shortcuts", "Start or stop wait mode"), ("W",),
          "ph.keyboard"),
    ShortcutSpec("toggle_wait_microphone", PRACTICE,
                 QT_TRANSLATE_NOOP("Shortcuts", "Wait mode with the microphone: on or off"),
          (), "ph.microphone", True),
    ShortcutSpec("toggle_my_voice", PRACTICE, QT_TRANSLATE_NOOP("Shortcuts", "My voice: on or off"),
          (), "ph.microphone", True),
    ShortcutSpec("toggle_key_lights", PRACTICE, QT_TRANSLATE_NOOP("Shortcuts", "Light the keys: on or off"), (),
          "ph.lightbulb", True),
    ShortcutSpec("toggle_take_recording", PRACTICE, QT_TRANSLATE_NOOP("Shortcuts", "Record a take: start or stop"),
          ("Ctrl+R",), "ph.record", True),
    ShortcutSpec("show_tuner", PRACTICE, QT_TRANSLATE_NOOP("Shortcuts", "Tuner"), ("Ctrl+T",), "ph.microphone",
                 is_global=True),
    ShortcutSpec("calibrate_input_latency", PRACTICE, QT_TRANSLATE_NOOP("Shortcuts", "Calibrate the input latency"), (),
          "ph.timer", is_global=True),
    ShortcutSpec("calibrate_input_latency_by_tapping", PRACTICE,
          QT_TRANSLATE_NOOP("Shortcuts", "Calibrate the input latency by tapping"), (), "ph.hand-pointing",
                 is_global=True),
    ShortcutSpec("toggle_play_along", TRACKS, QT_TRANSLATE_NOOP("Shortcuts", "Play along: on or off"), ("Y",),
                 "ph.hand",
          True),
    ShortcutSpec("show_play_along", TRACKS, QT_TRANSLATE_NOOP("Shortcuts", "Choose my part for Play along"), (),
          "ph.user-focus"),
    ShortcutSpec("mix_all", TRACKS, QT_TRANSLATE_NOOP("Shortcuts", "Mix: all tracks"), (), "ph.speaker-high", True),
    ShortcutSpec("mix_without_my_part", TRACKS, QT_TRANSLATE_NOOP("Shortcuts", "Mix: without my part"), (),
          "ph.speaker-simple-slash", True),
    ShortcutSpec("mix_only_my_part", TRACKS, QT_TRANSLATE_NOOP("Shortcuts", "Mix: only my part"), (),
          "ph.speaker-simple-high", True),
    ShortcutSpec("optimize_mix", TRACKS, QT_TRANSLATE_NOOP("Shortcuts", "Optimize the mix"), (), "ph.lightning"),
    ShortcutSpec("undo_mix", TRACKS, QT_TRANSLATE_NOOP("Shortcuts", "Undo the last mixer change"), (),
                 "ph.arrow-u-up-left"),
    ShortcutSpec("redo_mix", TRACKS, QT_TRANSLATE_NOOP("Shortcuts", "Redo the mixer change"), (),
                 "ph.arrow-u-up-right"),
    ShortcutSpec("toggle_video", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Show or hide the video"), ("Ctrl+1",),
          "ph.monitor-play", True),
    ShortcutSpec("toggle_keyboard", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Show or hide the keyboard"), ("Ctrl+2",),
          "painted.keyboard", True),
    ShortcutSpec("toggle_roll", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Show or hide the notes"), ("Ctrl+3",),
          "painted.roll", True),
    ShortcutSpec("toggle_score", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Show or hide the staff"), ("Ctrl+5",),
          "ph.music-notes-simple", True),
    ShortcutSpec("toggle_fingering", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Fingers on the piano: on or off"), (),
          "ph.hand-pointing", True),
    ShortcutSpec("choose_viewer", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Choose the viewer"), ("Ctrl+6",),
                 "ph.squares-four"),
    ShortcutSpec("toggle_split", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Split the stage in 2 viewers"), ("Ctrl+7",),
                 "ph.rows",
          True),
    ShortcutSpec("choose_part", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Choose the part to see"), ("Ctrl+8",),
          "ph.music-notes"),
    ShortcutSpec("back_to_my_part", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Back to my part"), (), "ph.user-focus"),
    ShortcutSpec("show_all_parts", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Multitrack: back to all the parts"),
          ("Ctrl+Shift+8",), "ph.stack"),
    ShortcutSpec("open_selected_part", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Multitrack: open the selected part"),
          ("Ctrl+Shift+9",), "ph.arrow-square-out"),
    ShortcutSpec("toggle_follow_playhead", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Multitrack: follow the playhead"), (),
          "ph.crosshair", True),
    ShortcutSpec("toggle_mixer", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Show or hide the mixer"), ("Ctrl+Alt+M",),
          "ph.faders", True),
    ShortcutSpec("toggle_mixer_maximized", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Mixer: maximize or restore"), (),
          "ph.arrows-out-simple", True),
    ShortcutSpec("show_whole_work", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Multitrack: see the whole work"), (),
          "ph.arrows-out-line-horizontal"),
    ShortcutSpec("toggle_compact_strings", VIEW,
                 QT_TRANSLATE_NOOP("Shortcuts", "Compact string viewers: only the neck"),
          (), "ph.arrows-in"),
    ShortcutSpec("note_sensitivity_up", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Part notes: more sensitive (more notes)"),
                 (),
          "ph.plus-circle"),
    ShortcutSpec("note_sensitivity_down", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Part notes: stricter (fewer notes)"),
                 (),
          "ph.minus-circle"),
    ShortcutSpec("note_sensitivity_reset", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Part notes: default sensitivity"), (),
          "ph.arrow-counter-clockwise"),
    ShortcutSpec("choose_note_engine", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Part notes: choose the engine"), (),
                 "ph.cpu"),
    ShortcutSpec("toggle_karaoke", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Show or hide the karaoke"), ("Ctrl+9",),
                 "ph.text-aa",
          True),
    ShortcutSpec("voice_mode_roll", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Voice viewer: roll with keyboard"), (),
          "ph.keyboard", True),
    ShortcutSpec("voice_mode_karaoke", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Voice viewer: karaoke lyrics"), (),
                 "ph.text-aa",
          True),
    ShortcutSpec("voice_mode_both", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Voice viewer: roll and karaoke"), (),
                 "ph.columns",
          True),
    ShortcutSpec("toggle_button_rings", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Button viewers: rings over the buttons"),
                 (),
          "ph.target", True),
    ShortcutSpec("button_system_c", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Button accordion: system C"), (),
                 "ph.grid-four",
          True),
    ShortcutSpec("button_system_b", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Button accordion: system B"), (),
                 "ph.grid-four",
          True),
    ShortcutSpec("button_rows_3", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Button accordion: 3 rows"), (), "ph.rows",
                 True),
    ShortcutSpec("button_rows_5", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Button accordion: 5 rows"), (), "ph.rows",
                 True),
    ShortcutSpec("toggle_drum_kit", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Show or hide the drum kit"), (), "ph.disc",
          True),
    ShortcutSpec("karaoke_settings", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Karaoke settings"), (),
                 "ph.sliders-horizontal"),
    ShortcutSpec("toggle_sidebar", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Show or hide the sidebar"), ("Ctrl+4",),
          "painted.sidebar", True),
    ShortcutSpec("toggle_roll_view", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Switch notes view: scroll or falling"),
                 ("V",),
          "painted.falling"),
    ShortcutSpec("notes_mode_own", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Notes in the viewer's own representation"), (),
          "ph.music-notes", True),
    ShortcutSpec("notes_mode_scroll", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Notes as a piano roll scrolling sideways"),
                 (),
          "painted.roll", True),
    ShortcutSpec("notes_mode_falling", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Notes as a piano roll falling"), (),
          "painted.falling", True),
    ShortcutSpec("toggle_fullscreen", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Fullscreen"), ("F11",), "ph.corners-out",
                 True),
    ShortcutSpec("exit_fullscreen", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Exit fullscreen"), ("Esc",), "ph.corners-in"),
    ShortcutSpec("cycle_keyboard_placement", VIEW,
          QT_TRANSLATE_NOOP("Shortcuts", "Fullscreen keyboard: next placement"), ("K",), "painted.keyboard"),
    ShortcutSpec("keyboard_placement_hidden", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Fullscreen keyboard: hidden"), (),
          "ph.eye-slash", True),
    ShortcutSpec("keyboard_placement_overlay", VIEW,
          QT_TRANSLATE_NOOP("Shortcuts", "Fullscreen keyboard: over the video keys"), (), "painted.keyboard", True),
    ShortcutSpec("keyboard_placement_floating", VIEW,
          QT_TRANSLATE_NOOP("Shortcuts", "Fullscreen keyboard: separate, floating"), (), "ph.picture-in-picture",
          True),
    ShortcutSpec("keyboard_placement_below", VIEW,
                 QT_TRANSLATE_NOOP("Shortcuts", "Fullscreen keyboard: below the video"),
          (), "ph.rows", True),
    ShortcutSpec("cycle_keyboard_mode", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Keyboard width: full, manual"), (),
          "ph.arrows-out-line-horizontal"),
    ShortcutSpec("align_keyboard", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Align the keyboard with the video"), (),
          "ph.crosshair", True),
    ShortcutSpec("reset_alignment", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Reset keyboard alignment"), (),
          "ph.arrow-counter-clockwise"),
    ShortcutSpec("cycle_source", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Next note source"), ("F",), "ph.stack"),
    ShortcutSpec("toggle_compare", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Compare two sources"), ("C",),
                 "ph.square-half",
          True),
    ShortcutSpec("toggle_notes", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Show or hide the notes in the roll"), ("N",),
          "ph.music-notes", True),
    ShortcutSpec("toggle_spectrogram", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Show or hide the spectrogram"), ("S",),
          "ph.waves", True),
    ShortcutSpec("zoom_in", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Zoom in the notes or the lanes"), ("+", "="),
                 "ph.magnifying-glass-plus"),
    ShortcutSpec("zoom_out", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Zoom out the notes or the lanes"), ("-",),
          "ph.magnifying-glass-minus"),
    ShortcutSpec("show_tracks", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Open or close the Tracks panel"), ("T",),
                 "ph.faders"),
    ShortcutSpec("show_markers", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Open the Markers panel"), (), "ph.bookmarks"),
    ShortcutSpec("show_annotations", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Open the Annotations panel"), (),
          "ph.note-pencil"),
    ShortcutSpec("show_loops", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Open the Loops panel"), (), "ph.repeat"),
    ShortcutSpec("show_practice", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Open the Practice panel"), (), "ph.barbell"),
    ShortcutSpec("show_audio", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Open the Audio panel"), (), "ph.headphones"),
    ShortcutSpec("show_work", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Open the Work panel"), (), "ph.sliders-horizontal"),
    ShortcutSpec("toggle_jobs", VIEW, QT_TRANSLATE_NOOP("Shortcuts", "Show or hide jobs"), ("Ctrl+J",), "ph.queue",
          is_checkable=True, is_global=True),
    ShortcutSpec("hand_left", HANDS, QT_TRANSLATE_NOOP("Shortcuts", "Move selected notes to the left hand"), ("1",),
          "ph.arrow-fat-left"),
    ShortcutSpec("hand_right", HANDS, QT_TRANSLATE_NOOP("Shortcuts", "Move selected notes to the right hand"), ("2",),
          "ph.arrow-fat-right"),
    ShortcutSpec("hand_swap", HANDS, QT_TRANSLATE_NOOP("Shortcuts", "Swap the hands of the selected notes"), ("X",),
          "ph.arrows-left-right"),
    ShortcutSpec("undo_hands", HANDS, QT_TRANSLATE_NOOP("Shortcuts", "Undo the last hand change"), (),
                 "ph.arrow-u-up-left"),
    ShortcutSpec("redo_hands", HANDS, QT_TRANSLATE_NOOP("Shortcuts", "Redo the hand change"), (),
                 "ph.arrow-u-up-right"),
    ShortcutSpec("clear_selection", HANDS, QT_TRANSLATE_NOOP("Shortcuts", "Clear the note selection"), (), "ph.x"),
    ShortcutSpec("show_chord_sheet", HARMONY, QT_TRANSLATE_NOOP("Shortcuts", "Chord sheet"), ("Ctrl+Shift+C",),
          "ph.file-text"),
    ShortcutSpec("reload_sources", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Reload note sources"), ("F5",),
                 "ph.arrows-clockwise", is_global=True),
    ShortcutSpec("show_library", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Back to the library"), ("Ctrl+B",),
                 "ph.arrow-left", is_global=True),
    ShortcutSpec("new_from_url", WORK, QT_TRANSLATE_NOOP("Shortcuts", "New work"), ("Ctrl+N",), "ph.plus",
                 is_global=True),
    ShortcutSpec("open_local", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Open local file"), ("Ctrl+O",), "ph.folder-open",
                 is_global=True),
    ShortcutSpec("search_youtube", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Search YouTube to import"), (),
                 "ph.magnifying-glass", is_global=True),
    ShortcutSpec("cancel_import_queue", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Cancel the import queue"), (),
                 "ph.x-circle", is_global=True),
    ShortcutSpec("export_video", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Export video"), ("Ctrl+E",), "ph.film-strip"),
    ShortcutSpec("export_audio", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Export audio"), ("Ctrl+Shift+E",),
                 "ph.speaker-high"),
    ShortcutSpec("clean_audio", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Clean the audio"), ("Ctrl+Shift+L",),
                 "ph.eraser"),
    ShortcutSpec("export_midi", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Export the MIDI of all the parts"), (),
                 "ph.music-notes"),
    ShortcutSpec("export_dawproject", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Export a DAWproject"), (), "ph.export"),
    ShortcutSpec("export_package", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Export the work package"), (), "ph.package"),
    ShortcutSpec("import_package", WORK, QT_TRANSLATE_NOOP("Shortcuts", "Import a work package"), (),
                 "ph.download-simple", is_global=True),
    ShortcutSpec("command_palette", APP, QT_TRANSLATE_NOOP("Shortcuts", "Command palette"), ("Ctrl+K",), "ph.command",
                 is_global=True),
    ShortcutSpec("show_settings", APP, QT_TRANSLATE_NOOP("Shortcuts", "Settings"), ("Ctrl+,",), "ph.gear-six",
                 is_global=True),
    ShortcutSpec("choose_library_folder", APP, QT_TRANSLATE_NOOP("Shortcuts", "Choose the library folder"), (),
          "ph.folder-open", is_global=True),
    ShortcutSpec("toggle_automatic_parallelism", APP, QT_TRANSLATE_NOOP("Shortcuts", "Automatic parallel jobs"), (),
          "ph.stack", is_checkable=True, is_global=True),
    ShortcutSpec("toggle_colorblind_palette", APP, QT_TRANSLATE_NOOP("Shortcuts", "Colorblind palette"), (),
          "ph.palette", is_checkable=True, is_global=True),
    ShortcutSpec("cycle_theme", APP, QT_TRANSLATE_NOOP("Shortcuts", "Theme: dark, light or follow the system"), (),
          "ph.circle-half", is_global=True),
    ShortcutSpec("show_help", APP, QT_TRANSLATE_NOOP("Shortcuts", "Keyboard shortcuts"), ("F1",), "ph.keyboard",
                 is_global=True),
    ShortcutSpec("show_about", APP, QT_TRANSLATE_NOOP("Shortcuts", "About Zapada Studio"), (), "ph.info",
                 is_global=True),
    ShortcutSpec("report_problem", APP, QT_TRANSLATE_NOOP("Shortcuts", "Report a problem..."), (), "ph.bug",
                 is_global=True),
    ShortcutSpec("quit", APP, QT_TRANSLATE_NOOP("Shortcuts", "Quit"), ("Ctrl+Q",), "ph.sign-out", is_global=True),
)

SHORTCUTS_BY_ID = {spec.action_id: spec for spec in SHORTCUTS}


def translated(text: str) -> str:
    return QCoreApplication.translate("Shortcuts", text)


def display_keys(spec: ShortcutSpec) -> str:
    """The keys of a shortcut as text: one key as it is, two as a whole translated phrase ("Ctrl+Y or Ctrl+Shift+Z")
    so each language orders and joins them its own way. No shortcut has more than 2 keys."""
    if len(spec.keys) == 2:
        first, second = spec.keys
        return QCoreApplication.translate("Shortcuts", "{first} or {second}").format(first=first, second=second)
    return "".join(spec.keys)


def display_keys_hint(action_id: str) -> str:
    """"(Ctrl+Shift+M)" of the shortcut of the action, or nothing if it has none yet."""
    spec = SHORTCUTS_BY_ID[action_id]
    return f"({display_keys(spec)})" if spec.keys else ""


def with_keys_hint(text: str, action_id: str) -> str:
    """`text` with its `{keys}` replaced by the shortcut of the action, so a text never names a key by hand."""
    return " ".join(text.format(keys=display_keys_hint(action_id)).split())


def tooltip_with_keys(text: str, spec: ShortcutSpec) -> str:
    """A tooltip text followed by the keys of `spec`, when it has any."""
    return f"{text}  ({display_keys(spec)})" if spec.keys else text


def tooltip_for(spec: ShortcutSpec) -> str:
    """Tooltip of a button: the action and its keys, if it has any."""
    return tooltip_with_keys(translated(spec.label), spec)
