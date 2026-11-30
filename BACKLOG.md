# Backlog — Gerenciamento MIND

Itens pendentes de análise ou desenvolvimento. Marque com `[x]` quando concluir.

## Bugs a investigar

- [ ] **"Concluído" disponível para quem não está na fase atual.**
  Relato: um funcionário conseguiu dar "Concluído" sem estar na fase atual; ele
  estava apenas numa etapa futura do roadmap.
  Hipóteses a verificar:
  - O botão "Concluído" aparece para todos que veem o card
    (`static/js/kanban.js`, `if (podeConcluir)`), sem checar se a pessoa está na
    equipe da fase atual.
  - Para perfil funcionário, o backend recusa quem não está na fase
    (`app.py`, "Você não está atribuído a esta fase"). Mas quem tem a função
    Diretor ou Gerente tem acesso de admin e passa direto pelo override
    (`api_concluir_fase` → `_executar_mover_proxima_fase`).
  - Levantar quem foi, em qual card, e o perfil efetivo dele no momento.

- [ ] **Card aparecendo para quem não tem relação com ele.**
  Relato: um funcionário via um card em que não estava designado (nem em fase
  passada, atual ou futura); ele só participava de outro card da mesma OS.
  Hipóteses a verificar:
  - Filtro de cards do funcionário: `ids_objetos_relacionados` e
    `calcular_relacao_funcionario` em `app.py`.
  - Dados antigos: módulos criados antes da atribuição da fase inicial, ou
    etapas do roadmap com `funcionario_id` herdado do responsável da OS.
  - Levantar o card, a OS, o funcionário e o histórico de fases (aba Histórico)
    para reproduzir.

## Melhorias

- [ ] **Voltar à fase anterior com comentário em caso de negativa** (funcionalidade nova).
  Quando a etapa for reprovada, permitir devolver o card à fase anterior com um
  comentário obrigatório explicando o motivo.

- [ ] **Barra de rolagem horizontal do board** (design).
  Melhorar a barra inferior de rolagem horizontal do kanban.

## Infraestrutura

- [ ] **Reunião com a equipe da Locaweb sobre o DNS.**
  O CNAME `sistema` → `webapp-XXXXXXX.pythonanywhere.com` não está publicado na
  zona do `mindcom.com.br`: o servidor `ns1.locaweb.com.br` responde NXDOMAIN e o
  serial da zona (`2022031001`) indica última alteração em março de 2022.
  Depois de publicado: ativar HTTPS (Let's Encrypt) no PythonAnywhere e ajustar
  `APP_URL=https://sistema.mindcom.com.br` no `.env`.
