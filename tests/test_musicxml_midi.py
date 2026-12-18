"""The MIDI file of a MusicXML score: one track per part with its sound, the notes as they sound (transposition, ties),
the tempo and the time signatures where the score puts them, and the percussion on channel 10."""
from __future__ import annotations

import io

import mido
import pytest

from zapada.score.musicxml_midi import musicxml_to_midi, musicxml_to_midi_bytes
from zapada.transcription.glides import Glide

TICKS = 480
SCORE = """<score-partwise version="3.0">
  <work><work-title>Song</work-title></work>
  <part-list>
    <score-part id="P1"><part-name>Piano</part-name>
      <midi-instrument id="P1-I1"><midi-channel>1</midi-channel><midi-program>1</midi-program></midi-instrument>
    </score-part>
    <score-part id="P2"><part-name>Clarinet</part-name>
      <midi-instrument id="P2-I1"><midi-channel>2</midi-channel><midi-program>72</midi-program></midi-instrument>
    </score-part>
    <score-part id="P3"><part-name>Drums</part-name>
      <midi-instrument id="P3-I36"><midi-channel>10</midi-channel><midi-unpitched>37</midi-unpitched>
      </midi-instrument>
    </score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction><sound tempo="90"/></direction>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><tie type="start"/><voice>1</voice>
      </note>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice></note>
      <note><chord/><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice></note>
      <note><rest/><duration>2</duration><voice>1</voice></note>
    </measure>
    <measure number="2">
      <attributes><time><beats>3</beats><beat-type>4</beat-type></time></attributes>
      <sound tempo="120"/>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>2</duration><tie type="stop"/><voice>1</voice>
      </note>
      <note><grace/><pitch><step>D</step><octave>4</octave></pitch><voice>1</voice></note>
      <note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice>
      </note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose>
      </attributes>
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration></note>
    </measure>
  </part>
  <part id="P3">
    <measure number="1">
      <attributes><divisions>1</divisions></attributes>
      <note><unpitched><display-step>C</display-step><display-octave>5</display-octave></unpitched><duration>1</duration>
        <instrument id="P3-I36"/></note>
    </measure>
  </part>
</score-partwise>
"""


def absolute(track: mido.MidiTrack) -> list[tuple[int, mido.Message]]:
    tick, found = 0, []
    for message in track:
        tick += message.time
        found.append((tick, message))
    return found


def notes_of(track: mido.MidiTrack) -> list[tuple[int, int, int, int]]:
    """(channel, pitch, start tick, end tick) of each note, by start."""
    open_notes, found = {}, []
    for tick, message in absolute(track):
        if message.type == "note_on":
            open_notes[message.note] = tick
        elif message.type == "note_off":
            found.append((message.channel, message.note, open_notes.pop(message.note), tick))
    return sorted(found, key=lambda entry: (entry[2], entry[1]))


@pytest.fixture(scope="module")
def midi() -> mido.MidiFile:
    return musicxml_to_midi(SCORE.encode())


def test_there_is_one_track_per_part_after_the_one_with_the_tempo_and_the_meter(midi):
    assert midi.type == 1 and midi.ticks_per_beat == TICKS
    assert [track.name for track in midi.tracks] == ["Song", "Piano", "Clarinet", "Drums"]


def test_the_tempo_and_the_time_signatures_sit_where_the_score_changes_them(midi):
    events = absolute(midi.tracks[0])
    tempos = [(tick, round(mido.tempo2bpm(message.tempo))) for tick, message in events if message.type == "set_tempo"]
    meters = [(tick, message.numerator, message.denominator) for tick, message in events
              if message.type == "time_signature"]
    assert tempos == [(0, 90), (4 * TICKS, 120)]
    assert meters == [(0, 4, 4), (4 * TICKS, 3, 4)]


def test_the_notes_keep_their_length_with_ties_chords_rests_and_without_grace_notes(midi):
    assert notes_of(midi.tracks[1]) == [
        (0, 60, 0, 5 * TICKS),
        (0, 64, 2 * TICKS, 3 * TICKS),
        (0, 67, 2 * TICKS, 3 * TICKS),
        (0, 66, 5 * TICKS, 7 * TICKS),
    ]


def test_each_part_has_its_sound_and_a_transposing_one_sounds_as_it_sounds(midi):
    programs = {track.name: [message.program for message in track if message.type == "program_change"]
                for track in midi.tracks[1:]}
    assert programs == {"Piano": [0], "Clarinet": [71], "Drums": []}
    assert notes_of(midi.tracks[2]) == [(1, 60, 0, 4 * TICKS)]  # a written D4 on a B flat clarinet sounds C4


def test_the_percussion_goes_on_channel_10_with_the_key_of_its_instrument(midi):
    assert notes_of(midi.tracks[3]) == [(9, 36, 0, TICKS)]


def test_the_bytes_read_back_as_the_same_file():
    again = mido.MidiFile(file=io.BytesIO(musicxml_to_midi_bytes(SCORE.encode())))
    assert [track.name for track in again.tracks] == ["Song", "Piano", "Clarinet", "Drums"]


def test_a_score_without_notes_or_not_partwise_is_refused():
    with pytest.raises(ValueError, match="no notes"):
        musicxml_to_midi(b'<score-partwise><part-list><score-part id="P1"/></part-list><part id="P1"/>'
                         b'</score-partwise>')
    with pytest.raises(ValueError, match="partwise"):
        musicxml_to_midi(b"<score-timewise/>")


def measure(number: int, step: str = "C", barlines: str = "", directions: str = "") -> str:
    """A 4/4 measure of one whole note (4 divisions); `barlines` and `directions` go in as they are."""
    attributes = "<attributes><divisions>1</divisions></attributes>" if number == 1 else ""
    left = barlines if "forward" in barlines or 'type="start"' in barlines else ""
    right = "" if left == barlines else barlines
    return (f'<measure number="{number}">{attributes}{left}{directions}<note><pitch><step>{step}</step>'
            f'<octave>4</octave></pitch><duration>4</duration></note>{right}</measure>')


def played_steps(*measures: str) -> list[tuple[str, int]]:
    """The steps ("C" to "G") and start beats of the notes of a one part score made of those measures."""
    score = ('<score-partwise version="3.0"><part-list><score-part id="P1"><part-name>A</part-name></score-part>'
             f'</part-list><part id="P1">{"".join(measures)}</part></score-partwise>')
    names = {60: "C", 62: "D", 64: "E", 65: "F", 67: "G"}
    track = musicxml_to_midi(score.encode()).tracks[1]
    return [(names[pitch], start // TICKS) for _, pitch, start, _ in notes_of(track)]


def test_a_repeated_section_is_played_twice_and_the_bars_after_it_move_later():
    forward = '<barline location="left"><repeat direction="forward"/></barline>'
    backward = '<barline location="right"><repeat direction="backward"/></barline>'
    assert played_steps(measure(1, "C", forward), measure(2, "D", backward), measure(3, "E")) == [
        ("C", 0), ("D", 4), ("C", 8), ("D", 12), ("E", 16)]


def test_a_repeat_without_a_forward_bar_goes_back_to_the_start_and_times_counts_the_passes():
    backward = '<barline location="right"><repeat direction="backward" times="3"/></barline>'
    assert [step for step, _ in played_steps(measure(1, "C"), measure(2, "D", backward), measure(3, "E"))] == [
        "C", "D", "C", "D", "C", "D", "E"]


def test_the_first_and_second_endings_are_played_on_their_own_pass():
    forward = '<barline location="left"><repeat direction="forward"/></barline>'
    first = ('<barline location="left"><ending number="1" type="start"/></barline>')
    first_end = '<barline location="right"><ending number="1" type="stop"/><repeat direction="backward"/></barline>'
    second = '<barline location="left"><ending number="2" type="start"/></barline>'
    second_end = '<barline location="right"><ending number="2" type="discontinue"/></barline>'
    measures = (measure(1, "C", forward), measure(2, "D", first + first_end), measure(3, "E", second + second_end),
                measure(4, "F"))
    assert played_steps(*measures) == [("C", 0), ("D", 4), ("C", 8), ("E", 12), ("F", 16)]


def test_da_capo_al_fine_goes_back_to_the_start_and_stops_at_the_fine():
    capo = '<direction><direction-type><words>D.C. al Fine</words></direction-type><sound dacapo="yes"/></direction>'
    fine = '<direction><direction-type><words>Fine</words></direction-type><sound fine="yes"/></direction>'
    assert [step for step, _ in played_steps(measure(1, "C"), measure(2, "D", directions=fine), measure(3, "E"),
                                             measure(4, "F", directions=capo))] == ["C", "D", "E", "F", "C", "D"]


def test_dal_segno_al_coda_jumps_to_the_segno_then_to_the_coda():
    segno = '<direction><direction-type><segno/></direction-type><sound segno="s"/></direction>'
    to_coda = '<direction><direction-type><words>To Coda</words></direction-type><sound tocoda="c"/></direction>'
    coda = '<direction><direction-type><coda/></direction-type><sound coda="c"/></direction>'
    jump = '<direction><direction-type><words>D.S.</words></direction-type><sound dalsegno="s"/></direction>'
    assert [step for step, _ in played_steps(
        measure(1, "C"), measure(2, "D", directions=segno), measure(3, "E", directions=to_coda),
        measure(4, "F", directions=jump), measure(5, "G", directions=coda))] == [
        "C", "D", "E", "F", "D", "E", "G"]


def test_a_jump_to_a_place_the_score_does_not_have_leaves_it_as_written_and_says_so(caplog):
    jump = '<direction><direction-type><words>D.S.</words></direction-type><sound dalsegno="s"/></direction>'
    with caplog.at_level("WARNING"):
        steps = played_steps(measure(1, "C"), measure(2, "D", directions=jump))
    assert steps == [("C", 0), ("D", 4)] and "segno" in caplog.text and "as written" in caplog.text


def test_an_octave_line_does_not_move_the_notes_again_because_the_pitch_is_already_the_one_that_sounds():
    line = ('<direction><direction-type><octave-shift type="down" size="8"/></direction-type></direction>')
    assert played_steps(measure(1, "C", directions=line)) == [("C", 0)]


def test_a_dynamics_mark_sets_the_velocity_of_the_notes_after_it():
    def mark(name: str) -> str:
        return f"<direction><direction-type><dynamics><{name}/></dynamics></direction-type></direction>"

    score = ('<score-partwise version="3.0"><part-list><score-part id="P1"><part-name>A</part-name></score-part>'
             '</part-list><part id="P1">' + measure(1, "C") + measure(2, "D", directions=mark("f"))
             + measure(3, "E", directions='<direction><sound dynamics="50"/></direction>')
             + measure(4, "F", directions=mark("pp")) + '</part></score-partwise>')
    track = musicxml_to_midi(score.encode()).tracks[1]
    assert [message.velocity for message in track if message.type == "note_on"] == [80, 96, 45, 33]


def one_bar(*notes: str) -> bytes:
    """A one part score in 4/4 (divisions 1) with the given `<note>` elements in one measure."""
    return ('<score-partwise version="3.0"><part-list><score-part id="P1"><part-name>A</part-name></score-part>'
            '</part-list><part id="P1"><measure number="1"><attributes><divisions>1</divisions></attributes>'
            f'{"".join(notes)}</measure></part></score-partwise>').encode()


def note(step: str, length: int = 1, notations: str = "", extra: str = "", octave: int = 4) -> str:
    return (f"<note><pitch><step>{step}</step><octave>{octave}</octave></pitch><duration>{length}</duration>{extra}"
            f"<notations>{notations}</notations></note>")


def events_of(track: mido.MidiTrack, kind: str) -> list[tuple[int, mido.Message]]:
    now, found = 0, []
    for message in track:
        now += message.time
        if message.type == kind:
            found.append((now, message))
    return found


GLISSANDO = (one_bar(note("C", 2, '<glissando type="start" number="1"/>'),
                     note("G", 2, '<glissando type="stop" number="1"/>')))


def test_a_glissando_bends_the_pitch_from_its_note_to_the_next_across_the_first_note():
    track = musicxml_to_midi(GLISSANDO).tracks[1]
    bends = events_of(track, "pitchwheel")
    values = [message.pitch for _, message in bends]
    assert bends[0][0] == 0 and values[0] == 0 and values[-1] == 0
    assert bends[-1][0] == 2 * TICKS
    rising = values[:-1]
    assert rising == sorted(rising) and 3500 < rising[-1] < 4096 * 7 / 12 * 2
    assert max(rising) * 12 / 8192 == pytest.approx(7, abs=0.3)
    assert [message.control for _, message in events_of(track, "control_change")][:4] == [101, 100, 6, 38]


def test_a_glissando_follows_the_real_curve_of_the_glide_when_it_is_given():
    curve = Glide(0.0, 1.0, 60, 67, 0.25, (0, 50, 600, 700, 700))
    track = musicxml_to_midi(GLISSANDO, [[curve]]).tracks[1]
    values = [message.pitch for _, message in events_of(track, "pitchwheel")][:-1]
    assert max(values) * 12 / 8192 > 6.0 and values[len(values) // 2] * 12 / 8192 > 5.5


def test_a_note_without_a_glissando_has_no_bend():
    assert not events_of(musicxml_to_midi(one_bar(note("C", 4))).tracks[1], "pitchwheel")


def test_lyrics_go_as_events_on_the_note_of_each_syllable():
    def lyric(text: str, syllabic: str) -> str:
        return f"<lyric><syllabic>{syllabic}</syllabic><text>{text}</text></lyric>"

    score = one_bar(note("C", 1, extra=lyric("Ma", "begin")), note("D", 1, extra=lyric("ña", "middle")),
                    note("E", 1, extra=lyric("na", "end")), note("F", 1, extra=lyric("sí", "single")))
    lyrics = events_of(musicxml_to_midi(score).tracks[1], "lyrics")
    assert [(at, message.text) for at, message in lyrics] == [(0, "Ma-"), (TICKS, "\xc3\xb1a-"), (2 * TICKS, "na"),
                                                              (3 * TICKS, "s\xc3\xad")]


def test_chord_symbols_go_as_text_events_at_their_beat():
    harmony = ('<harmony><root><root-step>B</root-step><root-alter>-1</root-alter></root><kind>minor-seventh</kind>'
               '<bass><bass-step>F</bass-step></bass></harmony>')
    score = one_bar(note("C", 2), harmony, note("D", 2))
    assert [(at, message.text) for at, message in events_of(musicxml_to_midi(score).tracks[1], "text")] == [
        (2 * TICKS, "Bbm7/F")]


def test_names_that_are_not_latin_are_written_as_utf_8():
    score = one_bar(note("C", 4)).replace(b"<part-name>A", "<part-name>歌".encode())
    data = musicxml_to_midi_bytes(score)
    assert "歌".encode() in data


def note_lengths(score: bytes) -> list[int]:
    return [end - start for _, _, start, end in notes_of(musicxml_to_midi(score).tracks[1])]


def test_staccato_is_shorter_than_a_plain_note_and_staccatissimo_shorter_still_and_tenuto_is_whole():
    def articulated(name: str) -> str:
        return f"<articulations><{name}/></articulations>"

    lengths = note_lengths(one_bar(note("C"), note("D", notations=articulated("staccato")),
                                   note("E", notations=articulated("staccatissimo")),
                                   note("F", notations=articulated("tenuto"))))
    assert lengths == [TICKS, TICKS // 2, TICKS // 4, TICKS]


def test_an_accent_and_a_marcato_are_louder_than_a_plain_note():
    def velocities(*kinds: str) -> list[int]:
        score = one_bar(*(note("C", 1, f"<articulations><{kind}/></articulations>" if kind else "") for kind in kinds))
        return [message.velocity for message in musicxml_to_midi(score).tracks[1] if message.type == "note_on"]

    plain, accent, marcato = velocities("", "accent", "strong-accent")
    assert plain < accent < marcato <= 127


def test_notes_under_a_slur_last_until_the_next_note_and_the_last_one_is_not_held():
    slur_start, slur_stop = '<slur type="start" number="1"/>', '<slur type="stop" number="1"/>'
    score = (b'<score-partwise version="3.0"><part-list><score-part id="P1"><part-name>A</part-name></score-part>'
             b'</part-list><part id="P1"><measure number="1"><attributes><divisions>2</divisions></attributes>'
             + note("C", 1, slur_start, "<voice>1</voice>").encode() + b'<forward><duration>1</duration></forward>'
             + note("D", 1, slur_stop, "<voice>1</voice>").encode() + b'</measure></part></score-partwise>')
    assert note_lengths(score) == [TICKS, TICKS // 2]
