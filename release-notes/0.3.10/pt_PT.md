### Adicionado

- Os glissandos e deslizes são detetados nas partes dos instrumentos que podem deslizar (cordas friccionadas, voz, trombones, clarinetes, saxofones, baixo sem trastes, gaita de boca): ficam guardados com as notas, soam como pitch bend com os sons dos instrumentos e no MIDI exportado, e são desenhados como a curva real da altura nos rolos, como um dedo a deslizar nas cordas e como uma linha de glissando na partitura.
- A coluna de cabeçalhos de pista do multipista pode ser redimensionada ao arrastar a sua pega (duplo clique para repor) e memoriza a largura.

### Alterado

- Uma pista que o modelo não ouve nem como o próprio instrumento nem como a família (um bandoneon entre os teclados) deixa de receber em silêncio o nome da família: pergunta "Acordeão ou bandoneon?" ou, para qualquer outro instrumento, qual dos mais próximos é. As 6 pistas da primeira separação também passam pelo classificador de instrumentos, e um baixo ouvido como contrabaixo é transcrito como tal, a menos que escolha outro instrumento. Quando o classificador ouve um instrumento diferente do que o nome de uma pista da primeira passagem indica (uma pista de piano que é um bandoneon), o painel Pistas pergunta qual é o instrumento, e a resposta dá nome à pista e define como é transcrita e mostrada. Reprocessar acrescenta a atribuição de nomes às obras antigas.
- Cada parte é agora transcrita com todos os motores adequados ao seu instrumento, e fica com aquele cujas notas melhor coincidem com o áudio da própria pista: um violino cujas notas do YourMT3 cobriam metade da melodia recebe agora o motor que a cobre. O menu Motor mostra primeiro a escolha automática ("Automático: Basic Pitch") com a pontuação de cada motor na sugestão; um motor escolhido pelo nome mantém-se quando a parte é transcrita de novo. Uma sensibilidade maior baixa agora também os limiares dos próprios motores (Basic Pitch e SwiftF0), pelo que encontra realmente mais notas.
- Uma pista de piano ouvida ou respondida como outro instrumento (um bandoneon) é transcrita com os motores desse instrumento e não com o modelo de piano.
- A voz cantada sintética passou da janela de importação para o menu Mudar som da pista de voz, onde se escolhe depois de a obra estar processada.

### Corrigido

- Uma nota longa que a transcrição cortava em várias notas iguais (comum com o Basic Pitch no violino e no bandoneon) sai agora como uma só nota quando o áudio da pista não mostra novo ataque no corte; as notas repetidas a sério (um novo golpe de arco, uma nota com a língua) continuam separadas, e todos os visores deixam um pequeno intervalo entre 2 notas repetidas da mesma altura para nunca parecerem uma só.
- Um passo que falha porque o disco está cheio ou excedeu a quota diz agora isso e em que pasta, e pode ser repetido depois de libertar espaço, em vez de terminar com um erro inesperado.
- Os passos deixam de falhar quando a pasta temporária do sistema está cheia ou acima da quota: usam uma pasta temporária própria no disco, removida quando o passo termina.
- Uma nota que aí vem aparece apenas como o seu anel de fecho em todos os desenhos de instrumentos, e só dentro da janela de antecipação: as cordas já não desenham as notas seguintes como pontos fixos com o dedo, e os painéis de sopros, bandoneon e acordeão já não mostram o passo seguinte, nem mesmo com Sem aviso. Os painéis de sopros ganham anéis nas chaves, válvulas, vara e orifícios da gaita de boca.
- Os nomes das pistas nos cabeçalhos do multipista já não são cortados enquanto a linha tem espaço (uma faixa compacta reduzia o nome a poucas letras), e um nome que não cabe aparece inteiro na sugestão.
