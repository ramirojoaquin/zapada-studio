"""Semilla de los id de Verovio.

Verovio inventa un `xml:id` al azar para cada elemento que el MusicXML no nombra, distinto en cada carga. Con una
semilla fija los mismos elementos reciben los mismos id siempre, sea cual sea la disposición o la transposición de la
página, y así el `score_id` que el motor guarda en notes.json es el id de la nota que la app dibuja."""

XML_ID_SEED = 7
