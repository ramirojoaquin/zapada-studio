### Añadido

- Renombra cualquier pista desde el panel Pistas o desde el multipista (doble clic en su nombre, o Renombrar en su menú), con sugerencias de todos los instrumentos del catálogo en el idioma de la interfaz mientras escribes. Al elegir un instrumento, la pista toma su ícono, su sonido y su visor; si el instrumento es de otro tipo, se ofrece rehacer sus notas. "Restaurar el nombre original" lo devuelve.
- La percusión se divide en sus instrumentos (bombo, caja, congas, shakers y más), cada uno una pista propia con sus propias notas. La percusión latina, de mano y orquestal suena con el sonido del instrumento correcto y un golpe distinto para cada nota, y la transcripción distingue los golpes de una conga y a qué instrumento corresponde cada golpe de una familia mezclada.
- La batería y la percusión tienen un dibujo de Partitura, con cada pentagrama nombrado según su instrumento, y la Partitura también se ve en el video exportado. Las filas de la batería y de la percusión tienen su ícono, se pueden arrastrar para reordenarlas y tienen botones M y S.
- Los acordes ahora se leen en 2 niveles, general y expandido, a partir del audio y de las notas de las partes separadas. Un control en la hoja de acordes, en la vista Notas y en el multipista elige cuál ves, y los acordes con varias notas añadidas se escriben como Am(add9,11).
- Exporta una partitura de las partes que elijas, o la parte de cualquier visor para cualquier instrumento. Se vuelve a grabar desde las notas en un solo compás y en la tonalidad de la obra, en el orden orquestal habitual y con pentagramas de percusión; cada pentagrama lleva el nombre de la lista de pistas, y suena sincronizada con la grabación, más limpia y a voces.
- La voz principal puede cantarse a partir de la letra: una voz sintética (CHiAKi, que se instala cuando la pides) canta la letra sobre las notas de la voz principal, y "Cantada por la voz sintética" es una fuente que puedes escuchar para esa pista.
- Los sonidos de instrumentos se eligen en la ventana del primer inicio y en Ajustes; los paquetes elegidos se descargan después de los motores y cuentan en la comprobación de disco, y "Instalar sin sonidos" los omite.
- El controlador de audio, la salida y el búfer se eligen en Ajustes y se aplican en vivo, y todos los sonidos de la app suenan por la salida elegida.
- Las barras de los visores tienen 6 zonas, con lo que suena mostrado en el encabezado, diseños mínimos y una barra de dos filas, y la barra del multipista tiene las mismas zonas. Un interruptor de notas que vienen y señales de anticipación muestran lo que se acerca antes de que suene.
- El menú de fuente tiene una flecha que lo señala, y la pista cantada cuenta en lo que suena.
- La ventana de importación nombra la pasada del Mega y muestra solo los instrumentos que encontró, y la ventana de descarga de motores nombra el archivo que está descargando.

### Cambiado

- El panel de video empieza oculto; el botón de video, arriba a la derecha, lo muestra.
- Las notas se muestran como un solo paso que se completa pista por pista, y la lista de pasos de la ventana de importación se dimensiona con la altura que de verdad ocupan sus filas, así que ya no se desplaza sin necesidad.
- El panel Pistas dice qué toca cada pista, con las mismas palabras que el encabezado del visor, y los sonidos MIDI se nombran en el idioma de la interfaz.
- Los nombres de las pistas de percusión mezclada y no identificada están traducidos, y el segundo nombre de un par de percusión se escribe con mayúscula inicial solo en la primera palabra en los idiomas distintos del inglés y del alemán.
- Los avisos se ven como el resto de la app, y un aviso que se ofrece de nuevo reemplaza al que ya se mostraba.
- Pasar una pista a MIDI es instantáneo porque las voces de la obra se cargan por adelantado, y las pistas se decodifican antes del sonido para que la reproducción se entrecorte menos.
- La separación de voces y la del Mega se ejecutan una después de la otra, y un Mega en marcha se ensancha cuando termina otro paso de IA, lo que acelera la importación de una obra grande.
- Dividir la letra en líneas y comprobar dónde está presente una parte son más rápidos, y las notas se transcriben sin un ajuste de memoria que ralentizaba algunas computadoras.
- Cuando dos cabezas separadas se superponen, la elección entre ellas usa la evidencia del clasificador de instrumentos.
- Los acordes siguen saliendo solo del audio cuando fallan las notas de las partes.

### Corregido

- La separación fina de la batería lleva el nombre de lo que es la batería ("Separación fina: percusión" o "Separación fina: batería") en la ventana de importación, el panel Trabajos, la sección Pasos y el diálogo Reprocesar, y su fila enumera lo que encontró al terminar, en lugar de las piezas del kit que habría podido encontrar.
- Los compases mantienen el mismo número de tiempos a lo largo de una canción: el pulso se decodifica con un modelo de puntero de compás en lugar de tomar cada pico del seguidor, de modo que los acentos sincopados y los contratiempos ya no cuentan como pulsos y los compases de una canción en 4/4 ya no alternan entre 1 y 7 tiempos. Las obras hechas antes muestran el pulso como desactualizado; Reprocesar lo detecta de nuevo y rehace los acordes.
- La hoja de acordes escribe sus compases en los mismos compases que la regla y el metrónomo (usaba compases fijos de 2 s sin partitura), y un cambio de acorde que cae unos milisegundos antes de una barra de compás pasa al compás que empieza ahí.
- Una pista de percusión toca su propio MIDI de batería, el solo funciona en todo tipo de pista en Original y en MIDI, y quitar el solo restaura la mezcla.
- Una grabación sigue sonando hasta que el MIDI que la reemplaza está listo, y una pista en vivo toca su MIDI una sola vez cuando hay un render suyo en el disco.
- Los golpes de percusión caen sobre sus ataques, y los inicios de ruido tenue ya no se toman por golpes.
- Las obras con archivos antiguos muestran un solo aviso de Reprocesar en lugar de varios.
- Un borrador de partitura escrito antes de los compases de un solo metro se marca como desactualizado, y una parte que se deja fuera al elegir las partes ya no deja atrás su grupo.
- Kit y Piezas están desactivados en la Partitura de la batería, con el motivo a la vista.
- Los anillos que marcan las notas en los visores empiezan dentro de su carril y se cierran sobre la nota.
- Una fila del panel Pistas justo en el borde de su ancho ya no oscila de un lado a otro.
- Las barras de los visores ya no se reajustan todo el tiempo.
- Un paquete de sonidos que varias partes necesitan a la vez se prepara entero, sin errores.
- Los acordes se ponderan según cuánto de cada parte suena en la mezcla, y cada cuadro de acorde se ubica en su centro.
