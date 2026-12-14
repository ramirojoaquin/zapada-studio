"""Seed of the Verovio ids.

Verovio invents a random `xml:id` for each element the MusicXML does not name, different on each load. With a fixed
seed the same elements always receive the same ids, whatever the page layout or transposition, so the `score_id` the
engine saves in notes.json is the id of the note the app draws."""

XML_ID_SEED = 7
