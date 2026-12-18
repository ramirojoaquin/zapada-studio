### Adicionado

- A exportação da partitura passa a gravar também MusicXML (comprimido) e MIDI. O MIDI é feito a partir da partitura exportada, pelo que os compassos, o andamento, as fórmulas de compasso e os instrumentos coincidem, com uma pista por parte, com repetições, casas, D.C. e D.S. já tocados e a intensidade das dinâmicas. Leva também o que o MIDI consegue exprimir: glissandos como pitch bend (seguindo a curva real do deslize quando a obra a tem), letra, cifras de acordes, staccatos, acentos, dinâmicas e ligaduras tocados como interpretação. Cada formato no diálogo de exportação, e o diálogo Exportar MIDI, explica numa linha para que serve e o que um editor de partituras não recupera de um MIDI (não o transforma de volta em símbolos).

### Corrigido

- O Sibelius passa a abrir o MusicXML exportado: antes recusava-o por ser "uma versão mais recente". A exportação usa agora MusicXML 3.0, também a partir de Exportar MusicXML no cartão da biblioteca.
- A guitarra, o bandolim, o baixo, o contrabaixo, o sintetizador e as madeiras, que ficavam mudos no Windows e no macOS quando o caminho da pasta de sons tinha um espaço (por exemplo "Zapada Studio" ou um utilizador com espaço no nome), voltam a tocar, e as pistas que tinham ficado mudas são refeitas sozinhas.
