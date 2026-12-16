### Adicionado

- Renomeie qualquer pista no painel Pistas ou no multipista (duplo clique no nome, ou Renomear no menu da pista), com sugestões de todos os instrumentos do catálogo no idioma da interface enquanto escreve. Ao escolher um instrumento, a pista fica com o ícone, o som e o visualizador dele; um novo tipo de instrumento oferece refazer as notas. "Repor o nome original" devolve o nome anterior.
- A percussão é dividida nos seus instrumentos (bombo, caixa, congas, shakers e mais), cada um uma pista própria com as suas notas. A percussão latina, de mão e orquestral toca com o som do instrumento certo e uma pancada diferente para cada nota, e a transcrição distingue as pancadas de uma conga e a que instrumento pertence cada pancada de uma família mista.
- A bateria e a percussão têm um desenho de Partitura, com cada pauta com o nome do seu instrumento, e a Partitura também aparece no vídeo exportado. As linhas da bateria e da percussão têm o seu ícone, podem ser arrastadas para reordenar e têm botões M e S.
- Os acordes passam a ser lidos em 2 níveis, geral e expandido, a partir do áudio e das notas das partes separadas. Um controlo na cifra, na vista Notas e no multipista escolhe qual vê, e os acordes com várias notas acrescentadas escrevem-se como Am(add9,11).
- Exporte uma partitura das partes que escolher, ou a parte de qualquer visualizador para qualquer instrumento. É gravada de novo a partir das notas num só compasso e na tonalidade da obra, na ordem orquestral habitual e com pautas de percussão; cada pauta tem o nome da lista de pistas, e toca em sincronia com a gravação, mais limpa e em vozes.
- A voz principal pode ser cantada a partir da letra: uma voz sintética (CHiAKi, instalada quando a pede) canta a letra sobre as notas da voz principal, e "Cantada pela voz sintética" é uma fonte que pode ouvir nessa pista.
- Os sons dos instrumentos podem ser escolhidos na janela do primeiro arranque e em Definições; os pacotes escolhidos são descarregados depois dos motores e contam na verificação do disco, e "Instalar sem sons" dispensa-os.
- O controlador de áudio, a saída e o buffer escolhem-se em Definições e aplicam-se em direto, e todos os sons da aplicação tocam na saída escolhida.
- As barras dos visualizadores têm 6 zonas, com o que toca mostrado no cabeçalho, disposições mínimas e uma barra de duas linhas, e a barra do multipista tem as mesmas zonas. Um interruptor de próximas notas e indicações de antecipação mostram o que vem antes de soar.
- O menu de fonte tem uma seta que o assinala, e a pista cantada conta no que toca.
- A janela de importação indica a passagem do Mega e mostra só os instrumentos que ele encontrou, e a janela de descarga dos motores indica o ficheiro que está a descarregar.

### Alterado

- O painel de vídeo começa oculto; o botão de vídeo, no canto superior direito, mostra-o.
- As notas aparecem como um único passo que se preenche pista a pista, e a lista de passos da janela de importação tem a altura que as linhas realmente ocupam, por isso já não se desloca sem necessidade.
- O painel Pistas diz o que cada pista toca, com as mesmas palavras do cabeçalho do visualizador, e os sons MIDI têm o nome no idioma da interface.
- Os nomes das pistas de percussão mista e não identificada estão traduzidos, e o segundo nome de um par de percussão escreve-se com maiúscula só na primeira palavra nos idiomas que não o inglês e o alemão.
- Os avisos têm o mesmo aspeto do resto da aplicação, e um aviso oferecido de novo substitui o que já estava visível.
- Passar uma pista para MIDI é instantâneo porque as vozes da obra são carregadas antes, e as pistas são descodificadas antes do som para a reprodução falhar menos.
- A separação das vozes e a do Mega correm uma a seguir à outra, e um Mega em curso alarga-se quando termina outro passo de IA, o que acelera a importação de uma obra grande.
- Dividir a letra em linhas e verificar onde uma parte está presente ficaram mais rápidos, e as notas são transcritas sem uma definição de memória que tornava alguns computadores lentos.
- Quando duas cabeças separadas se sobrepõem, a escolha entre elas usa a evidência do classificador de instrumentos.
- Os acordes continuam a sair só do áudio quando as notas das partes falham.

### Corrigido

- A separação fina da bateria tem o nome do que a bateria é ("Separação fina: percussão" ou "Separação fina: bateria") na janela de importação, no painel Trabalhos, na secção Passos e na caixa Reprocessar, e a sua linha lista o que encontrou ao terminar, em vez das peças do kit que poderia ter encontrado.
- Os compassos mantêm o mesmo número de tempos ao longo da música: o pulso é descodificado com um modelo de ponteiro de compasso em vez de tomar cada pico do seguidor, por isso acentos sincopados e contratempos deixam de contar como pulsos e os compassos de uma música em 4/4 deixam de alternar entre 1 e 7 tempos. As obras feitas antes mostram o pulso como desatualizado; Reprocessar deteta-o de novo e refaz os acordes.
- A cifra escreve os seus compassos nos mesmos compassos da régua e do metrónomo (usava compassos fixos de 2 s sem partitura), e uma mudança de acorde a alguns milissegundos de uma barra de compasso passa para o compasso que começa aí.
- Uma pista de percussão toca o seu próprio MIDI de bateria, o solo funciona em todo o tipo de pista em Original e em MIDI, e retirar o solo repõe a mistura.
- Uma gravação continua a tocar até o MIDI que a substitui estar pronto, e uma pista em direto toca o seu MIDI uma única vez quando há um render dela no disco.
- As pancadas da percussão caem nos seus ataques, e os inícios de ruído fraco deixam de ser tomados por pancadas.
- As obras com ficheiros antigos mostram um único aviso de Reprocessar em vez de vários.
- Um rascunho de partitura escrito antes dos compassos de um só metro é marcado como desatualizado, e uma parte deixada de fora ao escolher as partes já não deixa o seu grupo para trás.
- Kit e Peças ficam desativados na Partitura da bateria, com o motivo à vista.
- Os anéis que marcam as notas nos visualizadores começam dentro da sua faixa e fecham-se sobre a nota.
- Uma linha do painel Pistas mesmo no limite da sua largura já não oscila de um lado para o outro.
- As barras dos visualizadores já não se reajustam o tempo todo.
- Um pacote de sons de que várias partes precisam ao mesmo tempo é preparado inteiro, sem erros.
- Os acordes são ponderados por quanto de cada parte soa na mistura, e cada quadro de acorde é marcado no seu centro.
