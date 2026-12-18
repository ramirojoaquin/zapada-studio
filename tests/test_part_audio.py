"""Sound of each instrument and MIDI audio of the parts: the single sounds table, an installed SFZ that is used by
touching nothing but the table, the MIDI with its General MIDI program, the render level and the cache that is
invalidated when
the notes (Sensitivity and Engine) or the sound change."""
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import mido
import numpy
import pytest
import soundfile

from zapada.audio import instrument_sounds, part_audio
from zapada.audio.instrument_sounds import (
    FAMILY_SOUNDS,
    INSTRUMENT_SOUNDS,
    PERCUSSION,
    ResolvedSound,
    gm,
    instrument_sound,
    resolve_sound,
)
from zapada.audio.mix_state import (
    CuratedMix,
    MixState,
    PartMode,
    TrackSettings,
    TrackSource,
    YourPart,
    part_gains,
    part_pans,
    save_mix_state,
)
from zapada.audio.percussion_kits import KitPiece, percussion_kit
from zapada.audio.soundfont import PEAK_TARGET, find_sfizz_render, find_soundfont_file
from zapada.instruments.catalog import load_catalog
from zapada.instruments.model import FAMILIES
from zapada.runtime import locations
from zapada.separation.stems import StemEntry, StemsManifest, write_manifest
from zapada.transcription.notes_io import PERCUSSION_CHANNEL, write_notes_file
from zapada.transcription.track_notes import track_notes_file, track_source
from zapada.works.work import WorkPaths

RATE = 22050
SECONDS = 2.0
HAS_FLUIDSYNTH = find_soundfont_file() is not None and shutil.which("fluidsynth") is not None
needs_fluidsynth = pytest.mark.skipif(not HAS_FLUIDSYNTH, reason="no FluidSynth or General MIDI soundfont")
needs_sfizz = pytest.mark.skipif(find_sfizz_render() is None, reason="no sfizz_render")

SOUNDS_DIR_ENV = locations.LOCATIONS_BY_KEY[locations.SOUNDS].variable


def write_tone(path: Path, seconds: float, rate: int = RATE, amplitude: float = 0.3) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    times = numpy.arange(int(seconds * rate)) / rate
    tone = (amplitude * numpy.sin(2 * numpy.pi * 220 * times)).astype(numpy.float32)
    soundfile.write(str(path), numpy.stack([tone, tone], axis=1), rate)


def write_notes(paths: WorkPaths, track: str, pitches: list[int]) -> Path:
    notes = [{"pitch": pitch, "start": 0.2 + index * 0.3, "end": 0.45 + index * 0.3, "velocity": 90}
             for index, pitch in enumerate(pitches)]
    path = track_notes_file(paths, track)
    write_notes_file(path, track_source(track), notes, [])
    return path


def make_band(root: Path) -> WorkPaths:
    """A work with separated bass and drums, each with its notes."""
    paths = WorkPaths(root)
    for name in ("bass", "drums"):
        write_tone(paths.stems_dir / f"{name}.flac", SECONDS)
    entries = [StemEntry(name, f"{name}.flac", "test", -16.0) for name in ("bass", "drums")]
    write_manifest(paths.stems_manifest_file, StemsManifest(sample_rate=RATE, stems=entries))
    write_notes(paths, "bass", [40, 43, 45])
    write_notes(paths, "drums", [36, 38, 42])
    return paths


def test_every_catalog_instrument_and_family_has_a_sound():
    catalog_ids = {instrument.id for instrument in load_catalog().instruments}
    generic = {instrument.id for instrument in load_catalog().by_family("generic")}
    assert catalog_ids - generic <= set(INSTRUMENT_SOUNDS)
    assert set(FAMILIES) - {"generic"} <= set(FAMILY_SOUNDS)
    assert all(0 <= sound.gm_program <= 127 for sound in INSTRUMENT_SOUNDS.values())


def test_general_midi_programs_follow_the_standard_numbering():
    assert INSTRUMENT_SOUNDS["violin"].gm_program == 40
    assert INSTRUMENT_SOUNDS["cello"].gm_program == 42
    assert INSTRUMENT_SOUNDS["bass-4-string"].gm_program == 33
    assert INSTRUMENT_SOUNDS["drum-kit"] is PERCUSSION and PERCUSSION.is_percussion
    assert INSTRUMENT_SOUNDS["choir"].gm_program == 52 and INSTRUMENT_SOUNDS["tenor"].gm_program == 53


def test_a_generic_sheet_takes_its_family_sound_and_without_family_the_piano():
    assert instrument_sound("roll", "bowed") == FAMILY_SOUNDS["bowed"]
    assert instrument_sound("roll", "percussion").is_percussion
    assert instrument_sound("roll") == INSTRUMENT_SOUNDS["piano"]
    assert instrument_sound("violin", "woodwind") == INSTRUMENT_SOUNDS["violin"]


def test_an_installed_sfz_is_used_by_touching_only_the_table(tmp_path, monkeypatch):
    sfz = tmp_path / "sounds/strings/test-library/violin.sfz"
    sfz.parent.mkdir(parents=True)
    sfz.write_text("<region> sample=tone.wav")
    environ = {SOUNDS_DIR_ENV: str(tmp_path / "sounds")}
    assert not resolve_sound("violin", environ=environ).is_sampled
    monkeypatch.setitem(INSTRUMENT_SOUNDS, "violin", gm(41, "strings/test-library/violin.sfz"))
    resolved = resolve_sound("violin", environ=environ)
    assert resolved.sfz == sfz and resolved.describe() == f"sfz:{sfz}"
    assert not resolve_sound("violin", has_sfizz=False, environ=environ).is_sampled
    sfz.unlink()
    assert resolve_sound("violin", environ=environ).describe() == "gm:40"


def test_the_part_midi_carries_its_program_or_the_percussion_channel():
    notes = [{"pitch": 60, "start": 0.0, "end": 0.5, "velocity": 70}]
    violin = resolve_sound("violin", has_sfizz=False)
    messages = [message for message in part_audio.build_part_midi(notes, [], violin).tracks[1]
                if not message.is_meta]
    assert messages[0] == mido.Message("program_change", channel=0, program=40, time=0)
    drums = part_audio.build_part_midi(notes, [], resolve_sound("drum-kit", has_sfizz=False))
    channels = {message.channel for message in drums.tracks[1] if not message.is_meta}
    assert channels == {PERCUSSION_CHANNEL}
    assert not any(message.type == "program_change" for message in drums.tracks[1])


def test_the_render_matches_the_track_level_without_clipping_and_its_length():
    samples = numpy.full((100, 2), 0.01, dtype=numpy.float32)
    leveled = part_audio.level_render(samples, 0.1, 150)
    assert leveled.shape == (150, 2)
    assert numpy.isclose(numpy.max(numpy.abs(leveled)), 0.1 * numpy.sqrt(1.5), rtol=1e-3)
    loud = part_audio.level_render(samples, 5.0, 50)
    assert loud.shape == (50, 2) and numpy.isclose(numpy.max(numpy.abs(loud)), PEAK_TARGET, rtol=1e-4)
    silent = numpy.zeros((10, 2), dtype=numpy.float32)
    assert not part_audio.level_render(silent, 0.1, None).any()


def test_workers_follow_the_setting_the_parts_the_cores_and_the_free_ram(monkeypatch):
    monkeypatch.setattr(part_audio.os, "cpu_count", lambda: 8)
    assert part_audio.pick_workers(12, 16000, {}) == part_audio.DEFAULT_WORKERS
    assert part_audio.pick_workers(2, 16000, {}) == 2
    assert part_audio.pick_workers(12, 16000, {part_audio.WORKERS_ENV: "99"}) == part_audio.MAX_WORKERS
    assert part_audio.pick_workers(12, part_audio.RAM_MARGIN_MB + 2 * part_audio.RENDER_RAM_MB, {}) == 2
    assert part_audio.pick_workers(12, part_audio.RAM_MARGIN_MB, {}) == 1
    monkeypatch.setattr(part_audio.os, "cpu_count", lambda: 3)
    assert part_audio.pick_workers(12, 16000, {part_audio.WORKERS_ENV: "99"}) == 3


@needs_fluidsynth
def test_every_part_with_notes_renders_at_the_mix_rate_and_length(tmp_path):
    paths = make_band(tmp_path)
    rendered = part_audio.render_parts(tmp_path)
    assert set(rendered) == {"bass", "drums"}
    for track, path in rendered.items():
        info = soundfile.info(path)
        assert (info.samplerate, info.frames) == (RATE, int(SECONDS * RATE))
        assert path.parent == part_audio.renders_dir(paths)
        samples, _ = soundfile.read(path)
        assert numpy.abs(samples).max() > 0.01, track
    assert part_audio.current_renders(tmp_path) == rendered


@needs_fluidsynth
def test_the_cache_is_reused_and_invalidated_when_the_notes_or_the_sound_change(tmp_path, monkeypatch):
    paths = make_band(tmp_path)
    first = part_audio.render_parts(tmp_path, ["bass"])["bass"]
    stamp = first.stat().st_mtime_ns
    assert part_audio.render_parts(tmp_path, ["bass"])["bass"] == first and first.stat().st_mtime_ns == stamp
    write_notes(paths, "bass", [41, 44])
    assert "bass" not in part_audio.current_renders(tmp_path)
    second = part_audio.render_parts(tmp_path, ["bass"])["bass"]
    assert second != first and not first.exists()
    monkeypatch.setitem(INSTRUMENT_SOUNDS, "bass-4-string", gm(35))
    assert "bass" not in part_audio.current_renders(tmp_path)
    third = part_audio.render_parts(tmp_path, ["bass"])["bass"]
    assert third != second and not second.exists()
    assert sorted(path.name for path in part_audio.renders_dir(paths).iterdir()) == [third.name]


@needs_sfizz
def test_an_installed_sfz_renders_the_part_with_sfizz(tmp_path, monkeypatch):
    make_band(tmp_path)
    library = tmp_path / "sounds/bass/test-library"
    write_tone(library / "tone.wav", 1.0, rate=44100, amplitude=0.5)
    (library / "bass.sfz").write_text("<region> sample=tone.wav pitch_keycenter=45 loop_mode=no_loop\n")
    monkeypatch.setenv(SOUNDS_DIR_ENV, str(tmp_path / "sounds"))
    monkeypatch.setitem(instrument_sounds.INSTRUMENT_SOUNDS, "bass-4-string", gm(34, "bass/test-library/bass.sfz"))
    part = next(part for part in part_audio.list_note_parts(tmp_path) if part.track == "bass")
    assert part_audio.resolve_part_sound(part).sfz == library / "bass.sfz"
    command = part_audio.build_part_command(part_audio.resolve_part_sound(part), Path("a.mid"), Path("a.wav"), RATE)
    assert Path(command[0]).name == "sfizz_render" and command[command.index("--samplerate") + 1] == str(RATE)
    rendered = part_audio.render_parts(tmp_path, ["bass"])["bass"]
    samples, rate = soundfile.read(rendered)
    assert rate == RATE and numpy.abs(samples).max() > 0.01


def test_a_percussion_sfz_renders_with_its_own_polyphony_and_quality(tmp_path, monkeypatch):
    monkeypatch.setattr(part_audio, "find_sfizz_render", lambda: "sfizz_render")
    drums = ResolvedSound(PERCUSSION, tmp_path / "drums.sfz")
    command = part_audio.build_part_command(drums, Path("a.mid"), Path("a.wav"), RATE)
    assert command[command.index("--polyphony") + 1] == "64" and command[command.index("--quality") + 1] == "1"
    piano = ResolvedSound(gm(1, "piano.sfz"), tmp_path / "piano.sfz")
    command = part_audio.build_part_command(piano, Path("a.mid"), Path("a.wav"), RATE)
    assert command[command.index("--polyphony") + 1] == "256" and command[command.index("--quality") + 1] == "3"
    assert drums.describe() != ResolvedSound(replace(PERCUSSION, polyphony=0), tmp_path / "drums.sfz").describe()


def test_a_staged_sfz_loads_its_samples_into_memory_so_the_render_does_not_wait_for_the_disk(tmp_path):
    library = tmp_path / "sounds/winds/vsco"
    library.mkdir(parents=True)
    (library / "Bassoon.sfz").write_text("<region> sample=Bassoon_C3.wav\n")
    (library / "Bassoon_C3.wav").write_bytes(b"")
    sound = instrument_sounds.InstrumentSound(0, sampled="winds/vsco/Bassoon.sfz")
    environ = {SOUNDS_DIR_ENV: str(tmp_path / "sounds")}
    resolved = instrument_sounds.resolve_sound_for(sound, environ=environ)
    staged = instrument_sounds.stage_sfz(resolved, tmp_path / "scratch", environ)
    text = staged.read_text()
    assert text.startswith(instrument_sounds.RAM_PRELOAD_HINT)
    assert text.endswith("<region> bend_up=1200 bend_down=-1200\n sample=Bassoon_C3.wav\n")
    assert (staged.parent / "Bassoon_C3.wav").is_symlink()


def test_the_piano_is_rendered_from_its_own_file_because_its_samples_do_not_fit_in_memory(tmp_path, monkeypatch):
    monkeypatch.setattr(part_audio, "find_sfizz_render", lambda: "sfizz_render")
    piano_sfz = tmp_path / "piano.sfz"
    piano = ResolvedSound(replace(gm(1, "piano.sfz"), sampled=instrument_sounds.PIANO_SAMPLED_SOUND), piano_sfz)
    command = part_audio.build_part_command(piano, Path("a.mid"), Path("a.wav"), RATE, scratch=tmp_path / "scratch")
    assert str(piano_sfz) in command and not (tmp_path / "scratch").exists()


SPLIT_TRACKS = ("vocals", "lead_vocals", "backing_vocals", "drums", "kick", "snare", "toms", "hi_hat", "ride",
                "crash", "bass", "piano", "other")
STRINGS = CuratedMix(parents={"other/bowed_strings": "other", "other/violin": "other/bowed_strings",
                              "other/woodwind": "other"})
PARTS = ("lead_vocals", "drums", "kick", "snare", "bass", "piano", "other/violin", "other/woodwind")


def sounding(state: MixState) -> set[str]:
    return {name for name, gain in part_gains(state, SPLIT_TRACKS, PARTS, STRINGS).items() if gain}


def test_part_gains_follow_mute_solo_volume_and_your_part_of_each_lane():
    state = MixState()
    assert part_gains(state, SPLIT_TRACKS, PARTS, STRINGS) == dict.fromkeys(PARTS, 1.0)
    state.tracks["bass"] = TrackSettings(is_soloed=True)
    assert sounding(state) == {"bass"}
    state.tracks["bass"] = TrackSettings()
    # A drum piece plays its own notes once it changes; the whole drums' MIDI is silent then.
    state.tracks["kick"] = TrackSettings(is_soloed=True)
    assert sounding(state) == {"kick"}
    state.tracks["kick"] = TrackSettings(is_muted=True)
    assert sounding(state) == set(PARTS) - {"drums", "kick"}
    state.tracks["kick"] = TrackSettings()
    state.tracks["vocals"] = TrackSettings(volume_percent=50)
    state.tracks["lead_vocals"] = TrackSettings(volume_percent=50)
    state.tracks["other/bowed_strings"] = TrackSettings(volume_percent=50)
    state.tracks["other/woodwind"] = TrackSettings(is_muted=True)
    gains = part_gains(state, SPLIT_TRACKS, PARTS, STRINGS)
    assert (gains["lead_vocals"], gains["other/violin"], gains["other/woodwind"]) == (0.25, 0.5, 0.0)
    state.tracks["other/violin"] = TrackSettings(is_soloed=True)
    assert sounding(state) == {"other/violin"}
    state = MixState(is_your_part_enabled=True, your_part=YourPart(track="piano", mode=PartMode.MUTED))
    assert part_gains(state, SPLIT_TRACKS, PARTS, STRINGS)["piano"] == 0.0
    assert part_gains(MixState(), SPLIT_TRACKS, ("unknown",), STRINGS) == {"unknown": 0.0}


def test_part_pans_are_the_pans_of_each_lane():
    state = MixState()
    state.tracks["vocals"] = TrackSettings(pan_percent=-20)
    state.tracks["lead_vocals"] = TrackSettings(pan_percent=-30)
    state.tracks["other/violin"] = TrackSettings(pan_percent=40)
    pans = part_pans(state, SPLIT_TRACKS, PARTS, STRINGS)
    assert pans["lead_vocals"] == pytest.approx(-0.5) and pans["other/violin"] == pytest.approx(0.4)
    assert pans["bass"] == 0.0


def test_a_sampled_sound_fits_each_note_to_its_library():
    sound = instrument_sounds.InstrumentSound(0, sampled="x.sfz", note_offset=12, sampled_range=(40, 60))
    assert instrument_sounds.sampled_note(sound, 50) == 62
    assert instrument_sounds.sampled_note(sound, 30) == 54
    assert instrument_sounds.sampled_note(sound, 75) == 63
    narrow = instrument_sounds.InstrumentSound(0, sampled="x.sfz", sampled_range=(38, 48))
    assert instrument_sounds.sampled_note(narrow, 60) == 48
    kit = percussion_kit({36: KitPiece("", 36), 48: KitPiece("", 48), 88: KitPiece("c.sfz", 60)}, {50: 48})
    drums = instrument_sounds.InstrumentSound(0, is_percussion=True, sampled="x.sfz", kit=kit)
    assert [instrument_sounds.sampled_note(drums, pitch) for pitch in (50, 36, 88, 112)] == [48, 36, 88, 36]


def test_the_sampled_midi_has_the_adjusted_notes_and_controllers_and_the_fallback_does_not(tmp_path):
    sound = instrument_sounds.InstrumentSound(33, sampled="x.sfz", note_offset=12, sampled_range=(40, 60),
                                              controllers=((100, 127),))
    notes = [{"pitch": 30, "start": 0.0, "end": 0.5, "velocity": 70}]
    sampled = part_audio.build_part_midi(notes, [], instrument_sounds.ResolvedSound(sound, tmp_path / "x.sfz"))
    messages = [message for message in sampled.tracks[1] if not message.is_meta]
    assert messages[0].type == "program_change"
    assert (messages[1].type, messages[1].control, messages[1].value) == ("control_change", 100, 127)
    assert [message.note for message in messages if message.type == "note_on"] == [54]
    fallback = part_audio.build_part_midi(notes, [], instrument_sounds.ResolvedSound(sound, None))
    types = [message.type for message in fallback.tracks[1] if not message.is_meta]
    assert types == ["program_change", "note_on", "note_off"]
    assert [message.note for message in fallback.tracks[1] if message.type == "note_on"] == [30]


def test_the_staged_sfz_bends_over_the_glides_range_in_place_of_its_own():
    text = "<control>\ndefault_path=x\n<group>\nbend_up=2400\nbend_down=-3600\n<region> sample=a.wav\n"
    staged = instrument_sounds.with_bend_range(text)
    assert "2400" not in staged and "3600" not in staged and "<control>\ndefault_path=x" in staged
    assert staged.count("bend_up=1200 bend_down=-1200") == 2


def glide_part(paths: WorkPaths) -> None:
    """The bass plays A3 for 2 s and glides 5 semitones up (to D4) from 0.3 to 0.6 s."""
    cents = [round(500 * (1 - numpy.cos(numpy.pi * index / 18)) / 2) for index in range(19)]
    glide = {"start": 0.3, "end": 0.588, "from": 57, "to": 62, "step": 0.016, "cents": cents}
    write_notes_file(track_notes_file(paths, "bass"), track_source("bass"),
                     [{"pitch": 57, "start": 0.1, "end": 1.9, "velocity": 100, "glide": glide}], [])


def dominant_hz(path: Path, start: float, end: float) -> float:
    samples, rate = soundfile.read(str(path))
    mono = samples.mean(axis=1) if samples.ndim > 1 else samples
    piece = mono[int(start * rate):int(end * rate)]
    spectrum = numpy.abs(numpy.fft.rfft(piece * numpy.hanning(len(piece)), n=1 << 18))
    low = int(150 * (1 << 18) / rate)
    return (low + int(numpy.argmax(spectrum[low:int(400 * (1 << 18) / rate)]))) * rate / (1 << 18)


@needs_sfizz
def test_sfizz_renders_the_glide_of_a_part(tmp_path, monkeypatch):
    paths = make_band(tmp_path)
    glide_part(paths)
    library = tmp_path / "sounds/bass/sine"
    library.mkdir(parents=True)
    (library / "sine.sfz").write_text("<region> sample=*sine ampeg_release=0.05\n")
    monkeypatch.setenv(SOUNDS_DIR_ENV, str(tmp_path / "sounds"))
    monkeypatch.setitem(instrument_sounds.INSTRUMENT_SOUNDS, "bass-4-string", gm(34, "bass/sine/sine.sfz"))
    rendered = part_audio.render_parts(tmp_path, ["bass"])["bass"]
    assert dominant_hz(rendered, 0.12, 0.28) == pytest.approx(220.0, rel=0.01)
    assert dominant_hz(rendered, 0.8, 1.8) == pytest.approx(293.66, rel=0.01)


@needs_fluidsynth
def test_fluidsynth_renders_the_glide_of_a_part(tmp_path, monkeypatch):
    paths = make_band(tmp_path)
    glide_part(paths)
    monkeypatch.setitem(instrument_sounds.INSTRUMENT_SOUNDS, "bass-4-string", gm(73))
    monkeypatch.setattr(part_audio, "find_sfizz_render", lambda: None)
    rendered = part_audio.render_parts(tmp_path, ["bass"])["bass"]
    assert dominant_hz(rendered, 0.12, 0.28) == pytest.approx(220.0, rel=0.02)
    assert dominant_hz(rendered, 0.8, 1.8) == pytest.approx(293.66, rel=0.02)


def test_a_karoryfer_sfz_is_staged_with_its_sample_directory(tmp_path):
    library = tmp_path / "sounds/guitar/lib"
    (library / "Programs").mkdir(parents=True)
    (library / "Samples").mkdir()
    (library / "Programs/main.sfz").write_text('#include "voice.sfz"\n')
    (library / "Programs/voice.sfz").write_text("<region> sample=$sample_dir/a.wav\n")
    sound = instrument_sounds.InstrumentSound(0, sampled="guitar/lib/Programs/main.sfz",
                                              samples_dir="guitar/lib/Samples")
    resolved = instrument_sounds.resolve_sound_for(sound, environ={SOUNDS_DIR_ENV: str(tmp_path / "sounds")})
    staged = instrument_sounds.stage_sfz(resolved, tmp_path / "scratch", {SOUNDS_DIR_ENV: str(tmp_path / "sounds")})
    assert staged.read_text().startswith("#define $sample_dir ../Samples\n")
    assert (staged.parent / "voice.sfz").is_symlink() and (staged.parent.parent / "Samples").is_symlink()
    assert instrument_sounds.stage_sfz(resolved, tmp_path / "scratch",
                                       {SOUNDS_DIR_ENV: str(tmp_path / "sounds")}) == staged


def test_the_same_sfz_staged_by_several_threads_at_once_is_built_once_and_whole(tmp_path, monkeypatch):
    """The live voices load 2 at a time and every percussion track has the drum kit's sound: two loaders stage the
    same SFZ together, and neither may fail or see it half built."""
    library = tmp_path / "sounds/drums/kit"
    (library / "Stereo").mkdir(parents=True)
    (library / "Samples").mkdir()
    (library / "Stereo/kit.sfz").write_text("<region> sample=../Samples/a.wav\n")
    (library / "Stereo/cymbals.sfz").write_text("<region> sample=../Samples/b.wav\n")
    (library / "Samples/a.wav").write_bytes(b"a")
    environ = {SOUNDS_DIR_ENV: str(tmp_path / "sounds")}
    kit = instrument_sounds.InstrumentSound(0, sampled="drums/kit/Stereo/kit.sfz")
    resolved = instrument_sounds.resolve_sound_for(kit, environ=environ)
    together = threading.Barrier(4)
    link_path = instrument_sounds.link_path

    def slow_link(target: Path, link: Path) -> None:
        time.sleep(0.02)
        link_path(target, link)

    monkeypatch.setattr(instrument_sounds, "link_path", slow_link)

    def stage() -> Path:
        together.wait()
        return instrument_sounds.stage_sfz(resolved, tmp_path / "scratch", environ, is_ram_based=False)

    with ThreadPoolExecutor(4) as pool:
        staged = set(pool.map(lambda _index: stage(), range(4)))
    assert len(staged) == 1
    root = staged.pop()
    assert root.read_text() == "<region> bend_up=1200 bend_down=-1200\n sample=../Samples/a.wav\n"
    assert (root.parent / "cymbals.sfz").is_symlink() and (root.parent.parent / "Samples").is_symlink()
    assert [path.name for path in (tmp_path / "scratch/sfz").iterdir()] == [root.parent.parent.name]


def test_staging_an_sfz_without_symbolic_links_mirrors_it_with_hard_links(tmp_path, monkeypatch):
    def refuse_symlinks(self, target, target_is_directory=False):
        raise OSError(1314, "A required privilege is not held by the client")

    monkeypatch.setattr(Path, "symlink_to", refuse_symlinks)
    library = tmp_path / "sounds/guitar/lib"
    (library / "Programs").mkdir(parents=True)
    (library / "Samples/deep").mkdir(parents=True)
    (library / "Programs/main.sfz").write_text('#include "voice.sfz"\n')
    (library / "Programs/voice.sfz").write_text("<region> sample=$sample_dir/a.wav\n")
    (library / "Samples/deep/a.wav").write_bytes(b"samples")
    sound = instrument_sounds.InstrumentSound(0, sampled="guitar/lib/Programs/main.sfz",
                                              samples_dir="guitar/lib/Samples")
    environ = {SOUNDS_DIR_ENV: str(tmp_path / "sounds")}
    staged = instrument_sounds.stage_sfz(instrument_sounds.resolve_sound_for(sound, environ=environ),
                                         tmp_path / "scratch", environ)
    assert (staged.parent / "voice.sfz").read_text() == "<region> sample=$sample_dir/a.wav\n"
    assert (staged.parent.parent / "Samples/deep/a.wav").read_bytes() == b"samples"


def test_a_cross_volume_staging_copies_the_file_when_hard_links_fail(tmp_path, monkeypatch):
    def refuse_links(source, destination):
        raise OSError(18, "Invalid cross-device link")

    monkeypatch.setattr(instrument_sounds.os, "link", refuse_links)
    source = tmp_path / "a.wav"
    source.write_bytes(b"samples")
    instrument_sounds.mirror_path(source, tmp_path / "copy.wav")
    assert (tmp_path / "copy.wav").read_bytes() == b"samples"


@needs_fluidsynth
def test_the_chosen_sound_of_a_track_changes_what_it_is_rendered_with_and_its_key(tmp_path):
    paths = make_band(tmp_path / "band")
    paths.work_file.write_text("{}", encoding="utf-8")
    before = {part.track: part for part in part_audio.list_note_parts(paths.root)}["bass"]
    assert before.sound_id == ""
    save_mix_state(paths, MixState(tracks={"bass": TrackSettings(source=TrackSource.MIDI, sound="ukulele")}))
    after = {part.track: part for part in part_audio.list_note_parts(paths.root)}["bass"]
    assert after.sound_id == "ukulele"
    resolved_before, resolved_after = part_audio.resolve_part_sound(before), part_audio.resolve_part_sound(after)
    assert resolved_after.sound != resolved_before.sound
    assert part_audio.render_key(after, resolved_after, RATE) != part_audio.render_key(before, resolved_before, RATE)


def test_a_sounds_folder_with_spaces_does_not_break_the_sample_directory(tmp_path):
    """sfizz ends a `#define` value at the first space, so the staged SFZ must not hold the absolute sounds path."""
    sounds = tmp_path / "Zapada Studio/sounds"
    library = sounds / "guitar/lib"
    (library / "Programs").mkdir(parents=True)
    (library / "Samples").mkdir()
    (library / "Programs/main.sfz").write_text("<control> default_path=$sample_dir/\n<region> sample=a.wav\n")
    sound = instrument_sounds.InstrumentSound(0, sampled="guitar/lib/Programs/main.sfz",
                                              samples_dir="guitar/lib/Samples")
    environ = {SOUNDS_DIR_ENV: str(sounds)}
    staged = instrument_sounds.stage_sfz(instrument_sounds.resolve_sound_for(sound, environ=environ),
                                         tmp_path / "scratch", environ)
    define = staged.read_text().splitlines()[0]
    assert " " not in define.removeprefix("#define $sample_dir ")
    assert (staged.parent / define.removeprefix("#define $sample_dir ")).resolve() == (library / "Samples").resolve()


@needs_sfizz
def test_a_silent_render_cached_by_the_old_version_is_made_again_with_a_sounds_path_with_spaces(tmp_path, monkeypatch):
    paths = make_band(tmp_path)
    write_notes(paths, "bass", [69])
    sounds = tmp_path / "Zapada Studio/sounds"
    library = sounds / "bass/lib"
    (library / "Programs").mkdir(parents=True)
    (library / "Samples").mkdir()
    time = numpy.arange(RATE) / RATE
    soundfile.write(library / "Samples/a4.wav", (0.5 * numpy.sin(2 * numpy.pi * 300 * time)).astype("float32"), RATE)
    (library / "Programs/main.sfz").write_text(
        "<control> default_path=$sample_dir/\n<region> sample=a4.wav pitch_keycenter=69 loop_mode=one_shot\n")
    monkeypatch.setenv(SOUNDS_DIR_ENV, str(sounds))
    monkeypatch.setitem(instrument_sounds.INSTRUMENT_SOUNDS, "bass-4-string",
                        gm(34, "bass/lib/Programs/main.sfz", samples_dir="bass/lib/Samples"))
    monkeypatch.setattr(part_audio, "RENDER_VERSION", 1)
    old = part_audio.render_parts(tmp_path, ["bass"])["bass"]
    soundfile.write(old, numpy.zeros((int(SECONDS * RATE), 2), dtype="float32"), RATE, subtype="PCM_16")
    monkeypatch.undo()
    monkeypatch.setenv(SOUNDS_DIR_ENV, str(sounds))
    monkeypatch.setitem(instrument_sounds.INSTRUMENT_SOUNDS, "bass-4-string",
                        gm(34, "bass/lib/Programs/main.sfz", samples_dir="bass/lib/Samples"))
    assert "bass" not in part_audio.current_renders(tmp_path)
    fresh = part_audio.render_parts(tmp_path, ["bass"])["bass"]
    assert fresh != old and not old.exists()
    assert dominant_hz(fresh, 0.25, 0.4) == pytest.approx(300.0, rel=0.02)
