"""Chords of a work and the analysis/chords.json document. The analysis (`analyze` with `nnls_chroma`) runs in its own
process and fuses the audio with the notes of the parts (`evidence`, `harmony_parts`) to decode 2 levels of chords
(`vocabulary`, `decoding`); the rest of the package is read and write of the document and chord sheets."""
