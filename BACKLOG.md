# Backlog — Gerenciamento MIND

Itens pendentes de análise ou desenvolvimento. Marque com `[x]` quando concluir.

## Bugs a investigar

- [x] **"Concluído" disponível para quem não está na fase atual.** *(corrigido na branch `bug1-concluido-fora-da-fase`)*
  Causa encontrada: corrida no editor "Roadmap e módulos da OS". A montagem do
  painel de um módulo era assíncrona (busca os funcionários elegíveis de cada
  fase). Ao trocar de módulo da mesma OS enquanto o anterior ainda carregava, a
  montagem atrasada sobrescrevia a tela: ela mostrava o card A, mas o card
  selecionado era o B. Trocar o funcionário e salvar gravava no card B — e, na
  etapa atual, colocava a pessoa na equipe da fase do B, que passava a poder dar
  "Concluído" nele. Reproduzido no navegador com rede lenta.
  O servidor já isolava por card (teste `tests/test_isolamento_entre_cards.py`):
  funcionário fora da fase recebe 403.
  Correções: painel montado de uma vez a partir do estado atual, montagens
  antigas descartadas; edição/salvar recusados se a tela não for do módulo
  selecionado; detalhe do card ignora respostas atrasadas de outro card; botão
  "Concluído"/"Aprovar" só aparece para funcionário que está na fase atual.
  Pendente: decidir se admin/gestor (inclusive Diretor/Gerente) continuam podendo
  concluir cards em que não estão na fase. Dados já gravados no card errado
  precisam ser conferidos e corrigidos manualmente.

- [ ] **Card aparecendo para quem não tem relação com ele.**
  Relato: um funcionário via um card em que não estava designado (nem em fase
  passada, atual ou futura); ele só participava de outro card da mesma OS.
  Causa provável: a mesma corrida do item acima, que grava o funcionário no
  card errado da mesma OS (ele passa a aparecer no roadmap ou na equipe do outro
  card). Confirmar com o card, a OS e o funcionário do relato; se os dados
  mostrarem a pessoa no roadmap/equipe do card, é este caso.

## Melhorias

- [ ] **Voltar à fase anterior com comentário em caso de negativa** (funcionalidade nova).
  Quando a etapa for reprovada, permitir devolver o card à fase anterior com um
  comentário obrigatório explicando o motivo.

- [ ] **Barra de rolagem horizontal do board** (design).
  Melhorar a barra inferior de rolagem horizontal do kanban.

- [ ] **Alterações aparecerem na hora, sem precisar atualizar a página.**
  Tudo o que for alterado (card movido ou concluído, atribuição, prioridade,
  comentário, roadmap, cadastro) deve aparecer imediatamente para todos que estão
  com o sistema aberto, sem F5.
  Situação atual: quem faz a ação vê o board recarregar; as outras pessoas (ou a
  mesma pessoa em outra aba, como Kanban e Prioridades) só veem ao atualizar.
  Pontos a levantar: em quais telas e situações isso foi percebido (a própria
  ação não apareceu, ou a ação de outra pessoa).
  Restrição técnica: o PythonAnywhere não suporta WebSockets. Caminho provável:
  as telas consultam periodicamente (ex.: a cada 10–20 s) um endereço leve que
  informa a última alteração e recarregam só quando algo mudou, sem perder o que
  a pessoa está digitando ou o modal aberto.

## Infraestrutura

- [ ] **Reunião com a equipe da Locaweb sobre o DNS.**
  O CNAME `sistema` → `webapp-XXXXXXX.pythonanywhere.com` não está publicado na
  zona do `mindcom.com.br`: o servidor `ns1.locaweb.com.br` responde NXDOMAIN e o
  serial da zona (`2022031001`) indica última alteração em março de 2022.
  Depois de publicado: ativar HTTPS (Let's Encrypt) no PythonAnywhere e ajustar
  `APP_URL=https://sistema.mindcom.com.br` no `.env`.
