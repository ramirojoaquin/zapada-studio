### Añadido

- El aviso de actualización muestra sus notas en el idioma de la interfaz.
- Cambiar el sonido ofrece cualquier instrumento: una pista con altura puede tomar cualquier instrumento con altura, agrupado por familia, mientras que la percusión sin altura ofrece solo baterías.
- Lo que viene tiene un solo control en la barra del visor, Sin aviso, Aparición o Anillo, con una ventana ajustable de 0,25 a 2 s (0,5 s por defecto) que fija cuánto antes de una nota aparece su aviso.

### Cambiado

- La actualización del motor de IA dice qué está haciendo en cada paso, con una barra de paso en movimiento, el progreso real, el tiempo transcurrido y una línea en palabras simples para cada fase.
- Los avisos de lo que viene son anillos nítidos y cortos que se cierran solo sobre el siguiente golpe, y aparecen únicamente en los dibujos de los instrumentos (teclado, batería, cuerdas y vientos); las vistas de rollo y de notas que caen ya no cambian con ellos.
- Los dos pasos del espectrograma se llaman "mezcla completa" y "pistas separadas", y el segundo cuenta las pistas hechas.

### Corregido

- Cada pista final recibe su espectrograma después de las separaciones finas y después de una división manual, y el paso figura como inconcluso hasta entonces.
- "en CPU (más lento)" aparece solo cuando un paso pensado para la tarjeta gráfica se ejecuta en el procesador; los pasos que se ejecutan en el procesador por diseño dicen solo "en CPU".
- Activar Lo que viene o pulsar S o M en el visor de batería ya no se queda colgado, y el visor ya no da saltos.
- La comprobación del motor detiene los procesos que inició cuando se agota el tiempo, y una tarjeta gráfica que falla la comprobación se anuncia antes de que la actualización pase al procesador.
