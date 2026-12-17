### Añadido

- Los glissandos y deslizamientos se detectan en las partes de los instrumentos que pueden deslizar (cuerdas frotadas, voz, trombones, clarinetes, saxofones, bajo sin trastes, armónica): se guardan con las notas, suenan como pitch bend con los sonidos de los instrumentos y en el MIDI exportado, y se dibujan como la curva real de la altura en los rollos, como un dedo que se desliza en las cuerdas y como una línea de glissando en la partitura.
- La columna de encabezados de pista del multipista se puede ajustar arrastrando su asa (doble clic para restablecerla) y recuerda su ancho.

### Cambiado

- Una pista que el modelo no oye ni como su instrumento ni como su familia (un bandoneón entre los teclados) ya no se nombra en silencio con el de la familia: pregunta "¿Acordeón o bandoneón?" o, para cualquier otro instrumento, cuál de los más cercanos es. Las 6 pistas de la primera separación también las juzga el clasificador de instrumentos, y un bajo oído como contrabajo se transcribe como tal salvo que elijas otro instrumento. Cuando el clasificador oye un instrumento distinto del que dice el nombre de una pista de la primera pasada (una pista de piano que es un bandoneón), el panel Pistas pregunta de qué instrumento se trata, y la respuesta da nombre a la pista y define cómo se transcribe y se muestra. Reprocesar agrega el nombrado a las obras anteriores.
- Cada parte se transcribe ahora con todos los motores que le convienen a su instrumento, y se queda con el que mejor coincide con el audio propio de la pista: un violín cuyas notas de YourMT3 cubrían la mitad de la melodía ahora recibe el motor que la cubre. El menú Motor muestra primero la elección automática ("Automático: Basic Pitch") con la puntuación de cada motor en su sugerencia; un motor que elijas por su nombre se mantiene cuando la parte se vuelve a transcribir. Una sensibilidad más alta ahora también baja los umbrales propios de los motores (Basic Pitch y SwiftF0), así que de verdad encuentra más notas.
- Una pista de piano oída o respondida como otro instrumento (un bandoneón) se transcribe con los motores de ese instrumento en lugar del modelo de piano.
- La voz cantada sintética pasó del diálogo de importación al menú Cambiar sonido de la pista de voz, donde se elige una vez procesada la obra.

### Corregido

- Una nota larga que la transcripción cortaba en varias notas iguales (frecuente con Basic Pitch en el violín y el bandoneón) ahora sale como una sola nota cuando el audio de la pista no muestra un ataque nuevo en el corte; las notas repetidas reales (un nuevo golpe de arco, una nota con la lengua) quedan separadas, y todos los visores dejan un pequeño espacio entre 2 notas repetidas de la misma altura para que nunca parezcan una sola.
- Un paso que falla porque el disco está lleno o superó su cuota ahora lo dice y en qué carpeta, y se puede reintentar tras liberar espacio, en lugar de terminar con un error inesperado.
- Los pasos ya no fallan cuando la carpeta temporal del sistema está llena o superó su cuota: usan una carpeta temporal propia en el disco, que se borra al terminar el paso.
- Una nota que viene se muestra solo como su anillo de cierre en todos los dibujos de instrumentos, y solo dentro de su ventana de anticipación: las cuerdas ya no dibujan las notas siguientes como puntos fijos con su dedo, y los paneles de vientos, bandoneón y acordeón ya no muestran de antemano el paso siguiente, ni siquiera con Sin aviso. Los paneles de vientos reciben anillos en las llaves, válvulas, vara y agujeros de la armónica.
- Los nombres de pista en los encabezados del multipista ya no se cortan mientras la fila tiene lugar (un carril compacto reducía el nombre a unas pocas letras), y un nombre que no cabe se ve completo en su sugerencia.
