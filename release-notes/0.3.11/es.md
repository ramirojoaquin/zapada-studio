### Añadido

- La exportación de la partitura ahora también escribe MusicXML (comprimido) y MIDI. El MIDI se arma a partir de la partitura exportada, así que sus compases, tempo, métricas e instrumentos coinciden, con una pista por parte, con las repeticiones, finales, D.C. y D.S. ya tocados y con la intensidad de las dinámicas. Además lleva lo que el MIDI puede expresar: glissandos como pitch bend (siguiendo la curva real del deslizamiento cuando la obra la tiene), letra, cifrados de acordes, staccatos, acentos, dinámicas y ligaduras tocados como interpretación. Cada formato del diálogo de exportación, y el diálogo Exportar MIDI, explica en una línea para qué sirve y qué no recupera un editor de partituras al abrir un MIDI (no lo convierte de nuevo en símbolos).

### Corregido

- Sibelius ahora abre el MusicXML exportado: antes lo rechazaba por ser "una versión más nueva". La exportación ahora usa MusicXML 3.0, también desde Exportar MusicXML en la tarjeta de la biblioteca.
- La guitarra, la mandolina, el bajo, el contrabajo, el sintetizador y las maderas, que no sonaban en Windows y macOS cuando la ruta de la carpeta de sonidos tenía un espacio (por ejemplo "Zapada Studio" o un usuario con espacio), ahora suenan, y las pistas que habían quedado mudas se vuelven a generar solas.
