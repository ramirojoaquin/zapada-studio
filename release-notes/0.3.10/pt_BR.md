### Adicionado

- Glissandos e deslizes são detectados nas partes dos instrumentos que podem deslizar (cordas friccionadas, voz, trombones, clarinetes, saxofones, baixo sem trastes, gaita): ficam guardados com as notas, tocam como pitch bend com os sons dos instrumentos e no MIDI exportado, e são desenhados como a curva real da altura nos rolos, como um dedo deslizando nas cordas e como uma linha de glissando na partitura.
- A coluna de cabeçalhos de faixa do multipista pode ser redimensionada arrastando sua alça (clique duplo para restaurar) e lembra a largura.

### Alterado

- Uma faixa que o modelo não ouve nem como o próprio instrumento nem como a família (um bandoneon entre os teclados) deixa de receber em silêncio o nome da família: pergunta "Acordeão ou bandoneon?" ou, para qualquer outro instrumento, qual dos mais próximos ele é. As 6 faixas da primeira separação também passam pelo classificador de instrumentos, e um baixo ouvido como contrabaixo é transcrito como tal, a menos que você escolha outro instrumento. Quando o classificador ouve um instrumento diferente do que o nome de uma faixa da primeira passada diz (uma faixa de piano que é um bandoneon), o painel Faixas pergunta qual é o instrumento, e a resposta dá nome à faixa e define como ela é transcrita e exibida. Reprocessar acrescenta a nomeação às obras antigas.
- Cada parte agora é transcrita com todos os motores adequados ao seu instrumento, e fica com aquele cujas notas melhor combinam com o áudio da própria faixa: um violino cujas notas do YourMT3 cobriam metade da melodia agora recebe o motor que a cobre. O menu Motor mostra primeiro a escolha automática ("Automático: Basic Pitch") com a pontuação de cada motor na dica; um motor escolhido pelo nome permanece quando a parte é transcrita de novo. Uma sensibilidade maior agora também baixa os limiares dos próprios motores (Basic Pitch e SwiftF0), então realmente encontra mais notas.
- Uma faixa de piano ouvida ou respondida como outro instrumento (um bandoneon) é transcrita com os motores desse instrumento, e não com o modelo de piano.
- A voz cantada sintética saiu da janela de importação e foi para o menu Mudar som da faixa de voz, onde é escolhida depois que a obra é processada.

### Corrigido

- Uma nota longa que a transcrição cortava em várias notas iguais (comum com o Basic Pitch no violino e no bandoneon) agora sai como uma só nota quando o áudio da faixa não mostra novo ataque no corte; notas repetidas de verdade (uma nova arcada, uma nota com a língua) continuam separadas, e todos os visores deixam um pequeno vão entre 2 notas repetidas da mesma altura para nunca parecerem uma só.
- Um passo que falha porque o disco está cheio ou estourou a cota agora avisa isso e em qual pasta, e pode ser tentado de novo depois de liberar espaço, em vez de terminar com um erro inesperado.
- Os passos não falham mais quando a pasta temporária do sistema está cheia ou acima da cota: usam uma pasta temporária própria no disco, removida quando o passo termina.
- Uma nota que vem aí aparece só como seu anel de fechamento em todos os desenhos de instrumentos, e apenas dentro da janela de antecipação: as cordas não desenham mais as próximas notas como pontos fixos com o dedo, e os painéis de sopros, bandoneon e acordeão não mostram mais o passo seguinte, nem mesmo com Sem aviso. Os painéis de sopros ganham anéis nas chaves, válvulas, vara e furos da gaita.
- Os nomes das faixas nos cabeçalhos do multipista não são mais cortados enquanto há espaço na linha (uma raia compacta espremia o nome em poucas letras), e um nome que não cabe aparece inteiro na dica.
