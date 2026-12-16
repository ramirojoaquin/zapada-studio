### Adicionado

- O aviso de atualização mostra suas notas no idioma da interface.
- Mudar o som oferece qualquer instrumento: uma faixa com altura pode usar qualquer instrumento com altura, agrupado por família, enquanto a percussão sem altura oferece apenas baterias.
- O que vem tem um único controle na barra do visualizador, Sem aviso, Aparecer ou Anel, com uma janela ajustável de 0,25 a 2 s (0,5 s por padrão) que define quanto antes de uma nota seu aviso aparece.

### Alterado

- A atualização do motor de IA diz o que está fazendo a cada passo, com uma barra de passo em movimento, o progresso real, o tempo decorrido e uma linha em palavras simples para cada fase.
- Os avisos do que vem são anéis nítidos e curtos que se fecham só sobre o próximo golpe, e aparecem apenas nos desenhos dos instrumentos (teclado, bateria, cordas e sopros); as vistas de rolo e de notas caindo não mudam mais com eles.
- Os dois passos do espectrograma se chamam "mixagem completa" e "faixas separadas", e o segundo conta as faixas prontas.

### Corrigido

- Cada faixa final recebe seu espectrograma depois das separações finas e depois de uma divisão manual, e o passo aparece como inacabado até lá.
- "na CPU (mais lento)" aparece só quando um passo feito para a placa de vídeo roda no processador; os passos que rodam no processador por projeto dizem apenas "na CPU".
- Ativar O que vem ou apertar S ou M no visualizador da bateria não trava mais, e o visualizador não dá mais saltos.
- A verificação do motor encerra os processos que iniciou quando o tempo se esgota, e uma placa de vídeo que falha na verificação é anunciada antes de a atualização passar para o processador.
