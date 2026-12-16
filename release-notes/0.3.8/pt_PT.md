### Adicionado

- O aviso de atualização mostra as suas notas no idioma da interface.
- Mudar o som oferece qualquer instrumento: uma pista com altura pode usar qualquer instrumento com altura, agrupado por família, enquanto a percussão sem altura oferece apenas baterias.
- O que vem tem um único controlo na barra do visualizador, Sem aviso, Aparecer ou Anel, com uma janela ajustável de 0,25 a 2 s (0,5 s por predefinição) que define quanto antes de uma nota o seu aviso aparece.

### Alterado

- A atualização do motor de IA diz o que está a fazer em cada passo, com uma barra de passo em movimento, o progresso real, o tempo decorrido e uma linha em palavras simples para cada fase.
- Os avisos do que vem são anéis nítidos e curtos que se fecham só sobre o próximo toque, e aparecem apenas nos desenhos dos instrumentos (teclado, bateria, cordas e sopros); as vistas de rolo e de notas a cair já não mudam com eles.
- Os dois passos do espectrograma chamam-se "mistura completa" e "pistas separadas", e o segundo conta as pistas concluídas.

### Corrigido

- Cada pista final recebe o seu espectrograma depois das separações finas e depois de uma divisão manual, e o passo aparece como inacabado até lá.
- "na CPU (mais lento)" aparece só quando um passo pensado para a placa gráfica corre no processador; os passos que correm no processador por conceção dizem apenas "na CPU".
- Ativar O que vem ou carregar em S ou M no visualizador da bateria já não bloqueia, e o visualizador já não dá saltos.
- A verificação do motor termina os processos que iniciou quando o tempo se esgota, e uma placa gráfica que falha a verificação é anunciada antes de a atualização passar para o processador.
