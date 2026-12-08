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
  Decisão sobre admin/gestor fora da fase e conferência dos dados: resolvidas
  pela equipe (08/12/2026).

- [x] **Card aparecendo para quem não tem relação com ele.** *(resolvido pela equipe em 08/12/2026)*
  Relato: um funcionário via um card em que não estava designado (nem em fase
  passada, atual ou futura); ele só participava de outro card da mesma OS.
  Causa provável: a mesma corrida do item acima, que grava o funcionário no
  card errado da mesma OS (ele passa a aparecer no roadmap ou na equipe do outro
  card). Confirmar com o card, a OS e o funcionário do relato; se os dados
  mostrarem a pessoa no roadmap/equipe do card, é este caso.

- [x] **Endpoint `/api/debug-db` público expondo a senha do banco.** *(removido na branch `seguranca-remover-debug-db`)*
  Respondia sem login com a `DATABASE_URL` (usuário e senha do MySQL) e
  tracebacks. Removido; `tests/test_seguranca.py` garante que nenhuma rota da API
  responde sem login. Recomendado: trocar a senha do MySQL no PythonAnywhere,
  já que o endereço ficou público desde 25/09/2026.

## Melhorias

- [x] **Voltar à fase anterior com comentário em caso de negativa.** *(branch `devolver-fase-com-comentario`)*
  Botão "↩ Devolver" no card e no detalhe, para quem está na fase atual e para
  admin/gestor. O card volta para a etapa anterior do roadmap (sem roadmap, para
  a última fase do histórico), com quem fez aquela fase (aprovações zeradas);
  na primeira etapa não há devolução. Motivo obrigatório vira comentário do card
  e vai por e-mail para a equipe; prazo novo opcional. Depois da correção, o
  "Concluído" segue o roadmap normalmente.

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

- [x] **DNS e domínio próprio.** *(concluído em 08/12/2026)*
  CNAME `sistema.mindcom.com.br` → `webapp-3277800.pythonanywhere.com` publicado na
  Locaweb; web app renomeado no PythonAnywhere; HTTPS com certificado Let's Encrypt
  ativo. Conferir: "Force HTTPS" ligado e `APP_URL=https://sistema.mindcom.com.br`.
