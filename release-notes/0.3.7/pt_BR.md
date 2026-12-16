### Adicionado

- Renomeie qualquer faixa pelo painel Faixas ou pelo multipista (clique duplo no nome, ou Renomear no menu da faixa), com sugestões de todos os instrumentos do catálogo no idioma da interface enquanto você digita. Ao escolher um instrumento, a faixa ganha o ícone, o som e o visualizador dele; um tipo novo de instrumento oferece refazer as notas. "Restaurar o nome original" devolve o nome anterior.
- A percussão é dividida em seus instrumentos (bumbo, caixa, congas, shakers e mais), cada um uma faixa própria com suas notas. A percussão latina, de mão e orquestral toca com o som do instrumento certo e uma batida diferente para cada nota, e a transcrição distingue as batidas de uma conga e a qual instrumento pertence cada batida de uma família mista.
- A bateria e a percussão têm um desenho de Partitura, com cada pauta nomeada pelo seu instrumento, e a Partitura também aparece no vídeo exportado. As linhas da bateria e da percussão têm seu ícone, podem ser arrastadas para reordenar e têm botões M e S.
- Os acordes agora são lidos em 2 níveis, geral e expandido, a partir do áudio e das notas das partes separadas. Um controle na cifra, na visão Notas e no multipista escolhe qual você vê, e acordes com várias notas adicionadas são escritos como Am(add9,11).
- Exporte uma partitura das partes que você escolher, ou a parte de qualquer visualizador para qualquer instrumento. Ela é gravada de novo a partir das notas em um só compasso e na tonalidade da obra, na ordem orquestral habitual e com pautas de percussão; cada pauta leva o nome da lista de faixas, e toca em sincronia com a gravação, mais limpa e em vozes.
- A voz principal pode ser cantada a partir da letra: uma voz sintética (CHiAKi, instalada quando você pede) canta a letra sobre as notas da voz principal, e "Cantada pela voz sintética" é uma fonte que você pode ouvir nessa faixa.
- Os sons dos instrumentos podem ser escolhidos na janela do primeiro início e em Configurações; os pacotes escolhidos são baixados depois dos motores e entram na verificação de disco, e "Instalar sem sons" os dispensa.
- O driver de áudio, a saída e o buffer são escolhidos em Configurações e aplicados ao vivo, e todos os sons do app tocam na saída escolhida.
- As barras dos visualizadores têm 6 zonas, com o que toca mostrado no cabeçalho, layouts mínimos e uma barra de duas linhas, e a barra do multipista tem as mesmas zonas. Uma chave de próximas notas e indicações de antecipação mostram o que vem antes de soar.
- O menu de fonte tem uma seta que o indica, e a faixa cantada conta no que toca.
- A janela de importação nomeia a passagem do Mega e mostra só os instrumentos que ele encontrou, e a janela de download dos motores nomeia o arquivo que está baixando.

### Alterado

- O painel de vídeo começa oculto; o botão de vídeo, no canto superior direito, o mostra.
- As notas aparecem como uma única etapa que se preenche faixa por faixa, e a lista de etapas da janela de importação tem a altura que as linhas realmente ocupam, então não rola mais sem necessidade.
- O painel Faixas diz o que cada faixa toca, com as mesmas palavras do cabeçalho do visualizador, e os sons MIDI são nomeados no idioma da interface.
- Os nomes das faixas de percussão mista e não identificada estão traduzidos, e o segundo nome de um par de percussão é escrito com inicial maiúscula só na primeira palavra nos idiomas diferentes do inglês e do alemão.
- Os avisos têm o mesmo visual do resto do app, e um aviso oferecido de novo substitui o que já estava na tela.
- Trocar uma faixa para MIDI é instantâneo porque as vozes da obra são carregadas antes, e as faixas são decodificadas antes do som para a reprodução travar menos.
- A separação das vozes e a do Mega rodam uma depois da outra, e um Mega em andamento se amplia quando outra etapa de IA termina, o que acelera a importação de uma obra grande.
- Dividir a letra em linhas e verificar onde uma parte está presente ficaram mais rápidos, e as notas são transcritas sem uma configuração de memória que deixava alguns computadores lentos.
- Quando duas cabeças separadas se sobrepõem, a escolha entre elas usa a evidência do classificador de instrumentos.
- Os acordes continuam saindo só do áudio quando as notas das partes falham.

### Corrigido

- A separação fina da bateria leva o nome do que a bateria é ("Separação fina: percussão" ou "Separação fina: bateria") na janela de importação, no painel Trabalhos, na seção Passos e no diálogo Reprocessar, e sua linha lista o que encontrou ao terminar, em vez das peças do kit que poderia ter encontrado.
- Os compassos mantêm o mesmo número de tempos ao longo da música: o pulso é decodificado com um modelo de ponteiro de compasso em vez de tomar cada pico do rastreador, então acentos sincopados e contratempos deixam de contar como pulsos e os compassos de uma música em 4/4 deixam de alternar entre 1 e 7 tempos. Obras feitas antes mostram o pulso como desatualizado; Reprocessar o detecta de novo e refaz os acordes.
- A cifra escreve seus compassos nos mesmos compassos da régua e do metrônomo (usava compassos fixos de 2 s sem partitura), e uma troca de acorde alguns milissegundos antes de uma barra de compasso vai para o compasso que começa ali.
- Uma faixa de percussão toca seu próprio MIDI de bateria, o solo funciona em todo tipo de faixa em Original e em MIDI, e tirar o solo restaura a mixagem.
- Uma gravação continua tocando até o MIDI que a substitui ficar pronto, e uma faixa ao vivo toca seu MIDI uma única vez quando há um render dela no disco.
- As batidas da percussão caem nos seus ataques, e os inícios de ruído fraco deixam de ser tomados por batidas.
- Obras com arquivos antigos mostram um único aviso de Reprocessar em vez de vários.
- Um rascunho de partitura escrito antes dos compassos de um só metro é marcado como desatualizado, e uma parte deixada de fora ao escolher as partes não deixa mais seu grupo para trás.
- Kit e Peças ficam desativados na Partitura da bateria, com o motivo à vista.
- Os anéis que marcam as notas nos visualizadores começam dentro da sua raia e se fecham sobre a nota.
- Uma linha do painel Faixas bem na borda da sua largura não fica mais oscilando de um lado para o outro.
- As barras dos visualizadores não se reajustam mais o tempo todo.
- Um pacote de sons de que várias partes precisam ao mesmo tempo é preparado inteiro, sem erros.
- Os acordes são ponderados por quanto de cada parte soa na mixagem, e cada quadro de acorde é marcado no seu centro.
