### Adicionado

- A exportação da partitura agora também grava MusicXML (compactado) e MIDI. O MIDI é feito a partir da partitura exportada, então compassos, andamento, fórmulas de compasso e instrumentos coincidem, com uma faixa por parte, com repetições, casas, D.C. e D.S. já tocados e a intensidade das dinâmicas. Ele também leva o que o MIDI consegue expressar: glissandos como pitch bend (seguindo a curva real do deslize quando a obra a tem), letra, cifras de acordes, staccatos, acentos, dinâmicas e ligaduras tocados como interpretação. Cada formato no diálogo de exportação, e o diálogo Exportar MIDI, explica em uma linha para que serve e o que um editor de partituras não recupera de um MIDI (ele não o transforma de volta em símbolos).

### Corrigido

- O Sibelius agora abre o MusicXML exportado: antes ele o recusava como sendo "uma versão mais nova". A exportação agora usa MusicXML 3.0, também a partir de Exportar MusicXML no cartão da biblioteca.
- O violão, o bandolim, o baixo, o contrabaixo, o sintetizador e as madeiras, que ficavam mudos no Windows e no macOS quando o caminho da pasta de sons tinha um espaço (por exemplo "Zapada Studio" ou um usuário com espaço no nome), agora tocam, e as faixas que tinham ficado mudas são refeitas sozinhas.
