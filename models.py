import json
from collections import namedtuple
from datetime import datetime, date

from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


def configure_db(app):
    """Inicializa o SQLAlchemy com as configurações do app."""
    db.init_app(app)


# ─── Tabela associativa: funcionario <-> funcao (N:N) ─────────────────────────

funcionario_funcao = db.Table(
    "funcionario_funcao",
    db.Column("id_funcionario", db.Integer, db.ForeignKey("funcionarios.id_func"), primary_key=True),
    db.Column("id_funcao", db.Integer, db.ForeignKey("funcoes.id_funcao"), primary_key=True),
)

# ─── Tabela associativa: fase <-> funcao (N:N) ───────────────────────────────

fase_funcao = db.Table(
    "fase_funcao",
    db.Column("id_fase", db.Integer, db.ForeignKey("fases.id_fase"), primary_key=True),
    db.Column("id_funcao", db.Integer, db.ForeignKey("funcoes.id_funcao"), primary_key=True),
)

# ─── Tabela associativa: objeto_fase <-> funcionario (N:N) ──────────────────

objeto_fase_funcionario = db.Table(
    "objeto_fase_funcionario",
    db.Column("id_objeto_fase", db.Integer, db.ForeignKey("objeto_fase.id"), primary_key=True),
    db.Column("id_funcionario", db.Integer, db.ForeignKey("funcionarios.id_func"), primary_key=True),
    db.Column("atribuido_em", db.DateTime, default=datetime.utcnow),
    db.Column("aprovado_em", db.DateTime, nullable=True),  # NULL = pendente, preenchido = aprovado
    # Posição na fila de trabalhos atuais do funcionário (1 = mais importante).
    # Só trabalhos atuais (fase ativa e ainda não aprovados pelo funcionário) têm
    # prioridade; mantida contígua (1..n) por prioridades.renumerar_prioridades().
    db.Column("prioridade", db.Integer, nullable=True),
)


# ─── Usuario (login/autenticação) ────────────────────────────────────────────

class Usuario(db.Model):
    __tablename__ = "usuarios"
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    nome = db.Column(db.String(150), nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False)
    hash_senha = db.Column(db.String(255), nullable=False)
    perfil = db.Column(db.String(20), nullable=False, default="funcionario")  # admin | gestor | funcionario
    ativo = db.Column(db.Boolean, default=True)
    criado_em = db.Column(db.DateTime, default=datetime.utcnow)
    trocar_senha = db.Column(db.Boolean, default=False)

    # Relacionamento com funcionario (1:1 opcional)
    funcionario = db.relationship("Funcionario", backref="usuario", uselist=False)

    @property
    def admin_por_funcao(self):
        """True se o funcionário ligado a este usuário tem uma função com acesso de
        admin (Config.FUNCOES_ADMIN, por padrão Diretor e Gerente)."""
        if not self.funcionario:
            return False
        from flask import current_app, has_app_context
        funcoes_admin = current_app.config.get("FUNCOES_ADMIN", []) if has_app_context() else []
        return any(f.nome_funcao.strip().lower() in funcoes_admin for f in self.funcionario.funcoes)

    @property
    def perfil_efetivo(self):
        """Perfil usado nas permissões: o cadastrado, promovido a admin pela função."""
        return "admin" if self.admin_por_funcao else self.perfil

    def to_dict(self):
        return {
            "id": self.id,
            "nome": self.nome,
            "email": self.email,
            "perfil": self.perfil_efetivo,
            "perfil_cadastrado": self.perfil,
            "admin_por_funcao": self.admin_por_funcao,
            "ativo": self.ativo,
            "criado_em": self.criado_em.isoformat() if self.criado_em else "",
            "trocar_senha": self.trocar_senha,
            "funcionario_id": self.funcionario.id_func if self.funcionario else None,
        }


# ─── Funcionario ──────────────────────────────────────────────────────────────

class Funcionario(db.Model):
    __tablename__ = "funcionarios"
    id_func = db.Column(db.Integer, primary_key=True, autoincrement=True)
    nome = db.Column(db.String(150), nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False)
    usuario_id = db.Column(db.Integer, db.ForeignKey("usuarios.id"), nullable=True)

    # N:N com funcoes
    funcoes = db.relationship("Funcao", secondary=funcionario_funcao, backref="funcionarios", lazy="subquery")

    # Projetos onde é responsável geral
    projetos_responsavel = db.relationship("Projeto", backref="responsavel", foreign_keys="Projeto.responsavel_id")

    def to_dict(self, include_funcoes=True):
        d = {
            "id": self.id_func,
            "nome": self.nome,
            "email": self.email,
            "usuario_id": self.usuario_id,
            "tem_login": self.usuario is not None and bool(self.usuario.ativo),
            "perfil": self.usuario.perfil_efetivo if self.usuario else None,
            "acesso": {
                "ativo": bool(self.usuario.ativo),
                "perfil_cadastrado": self.usuario.perfil,
                "perfil": self.usuario.perfil_efetivo,
                "admin_por_funcao": self.usuario.admin_por_funcao,
                "trocar_senha": bool(self.usuario.trocar_senha),
            } if self.usuario else None,
        }
        if include_funcoes:
            d["funcoes"] = [f.to_dict() for f in self.funcoes]
        return d


# ─── Funcao ───────────────────────────────────────────────────────────────────

class Funcao(db.Model):
    __tablename__ = "funcoes"
    id_funcao = db.Column(db.Integer, primary_key=True, autoincrement=True)
    nome_funcao = db.Column(db.String(100), unique=True, nullable=False)

    def to_dict(self):
        return {
            "id": self.id_funcao,
            "nome": self.nome_funcao,
        }


# ─── Fase ─────────────────────────────────────────────────────────────────────

class Fase(db.Model):
    __tablename__ = "fases"
    id_fase = db.Column(db.Integer, primary_key=True, autoincrement=True)
    nome_fase = db.Column(db.String(100), nullable=False)
    descricao = db.Column(db.String(255), nullable=True)
    cor = db.Column(db.String(7), default="#6366f1")  # Hex color para o Kanban
    ordem = db.Column(db.Integer, default=0)  # Posição sugerida
    ativa = db.Column(db.Boolean, default=True)  # Soft delete: False = oculta do Kanban

    # N:N com funcoes (funções exigidas por esta fase)
    funcoes_exigidas = db.relationship("Funcao", secondary=fase_funcao, backref="fases", lazy="subquery")

    def to_dict(self, include_funcoes=True):
        d = {
            "id": self.id_fase,
            "nome": self.nome_fase,
            "descricao": self.descricao or "",
            "cor": self.cor,
            "ordem": self.ordem,
            "ativa": self.ativa if self.ativa is not None else True,
        }
        if include_funcoes:
            d["funcoes_exigidas"] = [f.to_dict() for f in self.funcoes_exigidas]
        return d


# ─── Projeto ──────────────────────────────────────────────────────────────────

class Projeto(db.Model):
    __tablename__ = "projetos"
    projeto_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    os = db.Column(db.String(50), unique=True, nullable=False)  # Ordem de Serviço
    nome = db.Column(db.String(200), nullable=True) # Nome do projeto
    cliente = db.Column(db.String(150), nullable=True)
    solicitante = db.Column(db.String(150), nullable=True)
    descricao = db.Column(db.Text, nullable=True)
    comentario = db.Column(db.Text, nullable=True)
    data_inclusao = db.Column(db.Date, default=date.today)
    data_limite = db.Column(db.Date, nullable=False) # SLA macro do projeto
    responsavel_id = db.Column(db.Integer, db.ForeignKey("funcionarios.id_func"), nullable=True)

    # Relacionamentos
    objetos = db.relationship("Objeto", backref="projeto", lazy="dynamic", cascade="all, delete-orphan")

    def dias_restantes_sla(self):
        """Retorna os dias restantes até o prazo. Negativo = atraso."""
        if not self.data_limite:
            return None
        return (self.data_limite - date.today()).days

    def sla_flag(self):
        """Retorna a flag de SLA: 'Dentro do SLA' ou 'Fora do SLA'."""
        dias = self.dias_restantes_sla()
        if dias is None:
            return "Sem prazo"
        return "Dentro do SLA" if dias >= 0 else "Fora do SLA"

    def to_dict(self, include_historico=False):
        d = {
            "id": self.projeto_id,
            "os": self.os,
            "nome": self.nome or "",
            "cliente": self.cliente or "",
            "solicitante": self.solicitante or "",
            "descricao": self.descricao or "",
            "comentario": self.comentario or "",
            "data_inclusao": self.data_inclusao.isoformat() if self.data_inclusao else "",
            "data_limite": self.data_limite.isoformat() if self.data_limite else "",
            "responsavel_id": self.responsavel_id,
            "responsavel_nome": self.responsavel.nome if self.responsavel else "",
            "sla": {
                "flag": self.sla_flag(),
                "dias_restantes": self.dias_restantes_sla(),
            },
            "objetos": [o.to_dict() for o in self.objetos.all()]
        }
        if include_historico:
            d["comentarios"] = [c.to_dict() for c in Comentario.query.filter_by(
                projeto_id=self.projeto_id
            ).order_by(Comentario.criado_em.desc()).all()]
        return d


# ─── Utilitário: Parser de etapas pré-definidas ──────────────────────────────

def parse_etapas(raw):
    """Converte etapas_pre_definidas (CSV legado ou JSON rico) em lista padronizada.
    
    Retorna: [{"fase_id": int, "data_inicio": str|None, "data_limite": str|None,
               "funcionario_id": int|None}, ...]

    data_inicio é o início esperado da etapa e data_limite o fim esperado. O início
    é só uma previsão: o card só entra na etapa quando a anterior é concluída.
    """
    if not raw or not str(raw).strip():
        return []
    
    raw = str(raw).strip()
    
    # Tentar JSON primeiro (formato novo)
    if raw.startswith("["):
        try:
            parsed = json.loads(raw)
            result = []
            for item in parsed:
                if isinstance(item, dict):
                    result.append({
                        "fase_id": int(item.get("fase_id", 0)),
                        "data_inicio": item.get("data_inicio") or None,
                        "data_limite": item.get("data_limite") or None,
                        "funcionario_id": int(item["funcionario_id"]) if item.get("funcionario_id") else None,
                    })
                elif isinstance(item, (int, float)):
                    result.append({"fase_id": int(item), "data_inicio": None, "data_limite": None, "funcionario_id": None})
            return result
        except (json.JSONDecodeError, ValueError, TypeError):
            return []
    
    # Fallback: CSV legado ("1,4,5")
    try:
        return [
            {"fase_id": int(v.strip()), "data_inicio": None, "data_limite": None, "funcionario_id": None}
            for v in raw.split(",") if v.strip()
        ]
    except ValueError:
        return []


def serialize_etapas(etapas_list):
    """Serializa lista de etapas para armazenamento na coluna (JSON string)."""
    if not etapas_list:
        return None
    return json.dumps(etapas_list, ensure_ascii=False)


# Destino de uma devolução: fase, equipe que volta a atuar e responsável
DestinoDevolucao = namedtuple("DestinoDevolucao", "fase equipe responsavel_id")


# ─── Objeto ───────────────────────────────────────────────────────────────────

class Objeto(db.Model):
    __tablename__ = "objetos"
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    projeto_id = db.Column(db.Integer, db.ForeignKey("projetos.projeto_id"), nullable=False)
    nome = db.Column(db.String(200), nullable=False)
    descricao = db.Column(db.Text, nullable=True)
    data_limite = db.Column(db.Date, nullable=False) # SLA do objeto
    # Início esperado do módulo. Informativo: não move o card nem muda de fase sozinho
    data_inicio = db.Column(db.Date, nullable=True)
    # Preenchido quando a última fase do roadmap é concluída (módulo finalizado)
    concluido_em = db.Column(db.DateTime, nullable=True)
    responsavel_id = db.Column(db.Integer, db.ForeignKey("funcionarios.id_func"), nullable=True)
    fase_atual_id = db.Column(db.Integer, db.ForeignKey("fases.id_fase"), nullable=True)
    etapas_pre_definidas = db.Column(db.Text, nullable=True)  # JSON array de objetos ou CSV legado
    # LEGADO: flag antiga (0: sem flag, 1: Importante, 2: Prioridade, 3: Urgente).
    # Substituída pela prioridade numérica por funcionário (objeto_fase_funcionario.prioridade);
    # mantida só para a migração inicial e para permitir rollback.
    prioridade = db.Column(db.Integer, default=0)
    ordem_kanban = db.Column(db.Integer, default=0)

    # Relacionamentos
    fase_atual = db.relationship("Fase", foreign_keys=[fase_atual_id])
    historico_fases = db.relationship("ObjetoFase", backref="objeto", lazy="dynamic",
                                      order_by="ObjetoFase.data_entrada.desc()", cascade="all, delete-orphan")
    responsavel = db.relationship("Funcionario", foreign_keys=[responsavel_id])

    def dias_restantes_sla(self):
        """Retorna os dias restantes até o prazo do objeto. Negativo = atraso."""
        if not self.data_limite:
            return None
        return (self.data_limite - date.today()).days

    def sla_flag(self):
        dias = self.dias_restantes_sla()
        if dias is None:
            return "Sem prazo"
        return "Dentro do SLA" if dias >= 0 else "Fora do SLA"

    def dias_na_fase_atual(self):
        fase_ativa = ObjetoFase.query.filter_by(
            objeto_id=self.id, data_saida=None
        ).first()
        if not fase_ativa:
            return 0
        return (datetime.utcnow() - fase_ativa.data_entrada).days

    def calcular_indice_fase_atual(self):
        etapas_list = parse_etapas(self.etapas_pre_definidas)
        if not etapas_list:
            return -1
        
        etapas_ids = [e["fase_id"] for e in etapas_list]
        if not etapas_ids:
            return -1
            
        fase_atual = self.fase_atual_id
        if fase_atual not in etapas_ids:
            return -1
            
        indices = [i for i, x in enumerate(etapas_ids) if x == fase_atual]
        if len(indices) == 1:
            return indices[0]
            
        # Desambiguar usando histórico (do mais antigo pro mais novo)
        historico = self.historico_fases.all()  # order_by default is desc()
        fases_visitadas = [of.id_fase for of in reversed(historico)]
        
        if not fases_visitadas or fases_visitadas[-1] != fase_atual:
            fases_visitadas.append(fase_atual)
            
        best_idx = indices[0]
        max_match = -1
        
        for i in indices:
            match_len = 0
            h_idx = len(fases_visitadas) - 1
            e_idx = i
            while h_idx >= 0 and e_idx >= 0 and fases_visitadas[h_idx] == etapas_ids[e_idx]:
                match_len += 1
                h_idx -= 1
                e_idx -= 1
            if match_len > max_match:
                max_match = match_len
                best_idx = i
                
        return best_idx

    def alertas_inicio(self):
        """Alertas sobre datas de início previstas (nunca movem o card).

        - aguardando: o início previsto do módulo ainda não chegou
        - proxima_atrasada: o início previsto da próxima etapa já passou, mas
          a etapa atual ainda não foi concluída
        """
        hoje = date.today()
        alertas = {"aguardando": None, "proxima_atrasada": None}

        if self.data_inicio and self.data_inicio > hoje:
            alertas["aguardando"] = {
                "data": self.data_inicio.isoformat(),
                "dias": (self.data_inicio - hoje).days,
            }

        etapas = parse_etapas(self.etapas_pre_definidas)
        if etapas and self.has_proxima_etapa():
            idx = self.calcular_indice_fase_atual() if self.fase_atual_id else -1
            proxima = etapas[idx + 1] if idx + 1 < len(etapas) else None
            if proxima and proxima.get("data_inicio"):
                try:
                    inicio = date.fromisoformat(proxima["data_inicio"])
                except (ValueError, TypeError):
                    inicio = None
                if inicio and inicio < hoje:
                    fase = db.session.get(Fase, proxima["fase_id"])
                    alertas["proxima_atrasada"] = {
                        "data": inicio.isoformat(),
                        "dias": (hoje - inicio).days,
                        "fase_nome": fase.nome_fase if fase else "",
                    }
        return alertas

    def fase_anterior(self):
        """Para onde o card volta numa devolução, ou None.

        Com roadmap, é a etapa anterior à atual (na primeira etapa não há para onde
        voltar). Sem roadmap, ou com a fase atual fora dele, é a última fase
        encerrada do histórico diferente da atual. A equipe é a de quem fez aquela
        fase da última vez (ou o funcionário da etapa, se ela nunca foi feita).
        """
        if self.concluido_em or not self.fase_atual_id:
            return None
        etapas = parse_etapas(self.etapas_pre_definidas)
        idx = self.calcular_indice_fase_atual() if etapas else -1
        if idx == 0:
            return None

        encerradas = ObjetoFase.query.filter(
            ObjetoFase.objeto_id == self.id, ObjetoFase.data_saida.isnot(None)
        ).order_by(ObjetoFase.data_saida.desc(), ObjetoFase.id.desc())
        if idx > 0:
            etapa = etapas[idx - 1]
            ultima = encerradas.filter(ObjetoFase.id_fase == etapa["fase_id"]).first()
        else:
            etapa = None
            ultima = encerradas.filter(ObjetoFase.id_fase != self.fase_atual_id).first()
            if not ultima:
                return None

        if ultima:
            equipe, responsavel_id = list(ultima.funcionarios), ultima.responsavel_fase_id
        else:
            func = db.session.get(Funcionario, etapa["funcionario_id"]) if etapa.get("funcionario_id") else None
            equipe, responsavel_id = ([func] if func else []), (func.id_func if func else None)
        fase_id = etapa["fase_id"] if etapa else ultima.id_fase
        return DestinoDevolucao(db.session.get(Fase, fase_id), equipe, responsavel_id)

    def has_proxima_etapa(self):
        etapas_list = parse_etapas(self.etapas_pre_definidas)
        if not etapas_list:
            return False
            
        idx = self.calcular_indice_fase_atual()
        if idx == -1:
            return True # se tem fluxo mas a fase não tá nele, ele pode entrar na primeira fase
            
        return idx + 1 < len(etapas_list)

    def _fase_anterior_dict(self):
        destino = self.fase_anterior()
        if not destino or not destino.fase:
            return None
        return {
            "fase_id": destino.fase.id_fase,
            "fase_nome": destino.fase.nome_fase,
            "fase_cor": destino.fase.cor,
            "equipe": [f.nome for f in destino.equipe],
        }

    def to_dict(self, include_historico=False):
        fase_ativa = ObjetoFase.query.filter_by(objeto_id=self.id, data_saida=None).first()
        sla_fase = None
        if fase_ativa and fase_ativa.data_limite:
            dias_restantes_fase = fase_ativa.dias_restantes_sla()
            sla_fase = {
                "flag": "Dentro do SLA" if dias_restantes_fase >= 0 else "Fora do SLA",
                "dias_restantes": dias_restantes_fase,
                "data_limite": fase_ativa.data_limite.isoformat()
            }

        d = {
            "id": self.id,
            "projeto_id": self.projeto_id,
            "projeto_os": self.projeto.os if self.projeto else "",
            "projeto_nome": self.projeto.nome if self.projeto else "",
            "cliente": self.projeto.cliente if self.projeto else "",
            "solicitante": self.projeto.solicitante if self.projeto else "",
            "atividade": self.projeto.nome if self.projeto else "",
            "data_inclusao": self.projeto.data_inclusao.isoformat() if self.projeto and self.projeto.data_inclusao else "",
            "projeto_descricao": self.projeto.descricao if self.projeto else "",
            "projeto_comentario": self.projeto.comentario if self.projeto else "",
            "nome": self.nome,
            "descricao": self.descricao or "",
            "data_limite": self.data_limite.isoformat() if self.data_limite else "",
            "data_inicio": self.data_inicio.isoformat() if self.data_inicio else None,
            "alertas_inicio": self.alertas_inicio(),
            "responsavel_id": self.responsavel_id,
            "responsavel_nome": self.responsavel.nome if self.responsavel else "",
            "fase_atual_id": self.fase_atual_id,
            "fase_atual_nome": self.fase_atual.nome_fase if self.fase_atual else "",
            "fase_atual_cor": self.fase_atual.cor if self.fase_atual else "#94a3b8",
            "ordem_kanban": self.ordem_kanban,
            "sla": {
                "flag": self.sla_flag(),
                "dias_restantes": self.dias_restantes_sla(),
                "dias_na_fase": self.dias_na_fase_atual(),
            },
            "sla_fase": sla_fase,
            "etapas_pre_definidas": parse_etapas(self.etapas_pre_definidas),
            # Índice da etapa atual no roadmap (-1 = fase atual fora do roadmap).
            # Etapas até este índice já foram cumpridas e não podem ser alteradas.
            "indice_fase_atual": self.calcular_indice_fase_atual() if self.fase_atual_id else -1,
            "has_proxima_etapa": self.has_proxima_etapa(),
            "concluido_em": self.concluido_em.isoformat() if self.concluido_em else None,
            # Há fase em andamento: o card mostra "Concluído" (avança ou finaliza o módulo)
            "pode_concluir_fase": fase_ativa is not None and self.concluido_em is None,
            "funcionarios_fase_atual": [
                {"id": f.id_func, "nome": f.nome}
                for f in fase_ativa.funcionarios
            ] if fase_ativa else [],
            "aprovacao": fase_ativa.to_dict()["aprovacao"] if fase_ativa else {"aprovados": 0, "total": 0, "todos_aprovaram": True},
            "fase_ativa_id": fase_ativa.id if fase_ativa else None,
            "fase_anterior": self._fase_anterior_dict() if fase_ativa else None,
        }

        # Incluir se o usuário logado já aprovou (para o botão no card)
        if fase_ativa and fase_ativa.funcionarios:
            aprovacao_rows = fase_ativa._get_aprovacao_rows()
            d["aprovacao_funcionarios"] = [
                {
                    "id": f.id_func,
                    "nome": f.nome,
                    "aprovado_em": next(
                        (r.aprovado_em.isoformat() for r in aprovacao_rows if r.id_funcionario == f.id_func and r.aprovado_em),
                        None
                    ),
                }
                for f in fase_ativa.funcionarios
            ]
        else:
            d["aprovacao_funcionarios"] = []

        # Posição deste card na fila de cada funcionário da fase ativa
        from prioridades import prioridades_da_fase
        d["prioridades_fase_atual"] = prioridades_da_fase(fase_ativa) if fase_ativa else []

        if include_historico:
            d["historico"] = [h.to_dict() for h in self.historico_fases.all()]
            d["comentarios"] = [c.to_dict() for c in Comentario.query.filter_by(
                objeto_id=self.id
            ).order_by(Comentario.criado_em.desc()).all()]
        return d



# ─── ObjetoFase (histórico de fases do objeto) ─────────────────────────────

class ObjetoFase(db.Model):
    __tablename__ = "objeto_fase"
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    objeto_id = db.Column(db.Integer, db.ForeignKey("objetos.id"), nullable=False)
    id_fase = db.Column(db.Integer, db.ForeignKey("fases.id_fase"), nullable=False)
    data_entrada = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    data_saida = db.Column(db.DateTime, nullable=True)  # NULL = fase ativa
    data_limite = db.Column(db.Date, nullable=True)
    responsavel_fase_id = db.Column(db.Integer, db.ForeignKey("funcionarios.id_func"), nullable=True)

    # Relacionamentos
    fase = db.relationship("Fase")
    responsavel_fase = db.relationship("Funcionario", foreign_keys=[responsavel_fase_id])
    funcionarios = db.relationship("Funcionario", secondary=objeto_fase_funcionario,
                                    backref="fases_atribuidas", lazy="subquery")

    def dias_na_fase(self):
        fim = self.data_saida or datetime.utcnow()
        return (fim - self.data_entrada).days

    def dias_restantes_sla(self):
        if not self.data_limite:
            return None
        return (self.data_limite - date.today()).days

    # ── Helpers de aprovação ──────────────────────────────────────────────

    def _get_aprovacao_rows(self):
        """Retorna as linhas da tabela associativa para esta fase."""
        return db.session.execute(
            objeto_fase_funcionario.select().where(
                objeto_fase_funcionario.c.id_objeto_fase == self.id
            )
        ).fetchall()

    def total_aprovacoes(self):
        """Retorna (aprovados, total) de funcionários atribuídos."""
        rows = self._get_aprovacao_rows()
        total = len(rows)
        aprovados = sum(1 for r in rows if r.aprovado_em is not None)
        return aprovados, total

    def todos_aprovaram(self):
        """True se todos os funcionários atribuídos deram aprovação."""
        aprovados, total = self.total_aprovacoes()
        if total == 0:
            return True  # Sem funcionários = nada a aprovar
        return aprovados >= total

    def funcionario_ja_aprovou(self, funcionario_id):
        """True se o funcionário específico já aprovou esta fase."""
        row = db.session.execute(
            objeto_fase_funcionario.select().where(
                db.and_(
                    objeto_fase_funcionario.c.id_objeto_fase == self.id,
                    objeto_fase_funcionario.c.id_funcionario == funcionario_id,
                )
            )
        ).fetchone()
        return row is not None and row.aprovado_em is not None

    def to_dict(self):
        dias_restantes = self.dias_restantes_sla()
        aprovacao_rows = self._get_aprovacao_rows()
        aprovacao_map = {r.id_funcionario: r.aprovado_em for r in aprovacao_rows}
        aprovados, total = self.total_aprovacoes()

        return {
            "id": self.id,
            "fase_id": self.id_fase,
            "fase_nome": self.fase.nome_fase if self.fase else "",
            "fase_cor": self.fase.cor if self.fase else "#94a3b8",
            "data_entrada": self.data_entrada.isoformat() if self.data_entrada else "",
            "data_saida": self.data_saida.isoformat() if self.data_saida else None,
            "data_limite": self.data_limite.isoformat() if self.data_limite else None,
            "dias_restantes": dias_restantes,
            "sla_fase_flag": "Sem prazo" if dias_restantes is None else ("Dentro do SLA" if dias_restantes >= 0 else "Fora do SLA"),
            "dias_na_fase": self.dias_na_fase(),
            "responsavel_fase_id": self.responsavel_fase_id,
            "responsavel_fase_nome": self.responsavel_fase.nome if self.responsavel_fase else "",
            "funcionarios": [
                {
                    **f.to_dict(include_funcoes=False),
                    "aprovado_em": aprovacao_map.get(f.id_func, None).isoformat() if aprovacao_map.get(f.id_func) else None,
                }
                for f in self.funcionarios
            ],
            "aprovacao": {
                "aprovados": aprovados,
                "total": total,
                "todos_aprovaram": aprovados >= total if total > 0 else True,
            },
        }


# ─── EmailPendente (fila de envio de notificações) ───────────────────────────

class EstadoSistema(db.Model):
    """Linha única (id=1) com um contador que aumenta a cada alteração feita pela
    API. As telas consultam esse número periodicamente e recarregam quando ele
    muda — assim todos veem as mudanças sem atualizar a página."""
    __tablename__ = "estado_sistema"
    id = db.Column(db.Integer, primary_key=True)
    versao = db.Column(db.Integer, nullable=False, default=0)


class EmailPendente(db.Model):
    """Fila de e-mails. As notificações são gravadas aqui junto com a ação que as
    gerou (se a ação falhar, o e-mail some no rollback) e enviadas depois que a
    resposta já foi entregue ao usuário. Falhas ficam na fila para nova tentativa."""
    __tablename__ = "emails_pendentes"
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    destinatario = db.Column(db.String(150), nullable=False)
    assunto = db.Column(db.String(255), nullable=False)
    corpo_html = db.Column(db.Text, nullable=False)
    tipo = db.Column(db.String(40), nullable=False, default="geral")
    criado_em = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    enviado_em = db.Column(db.DateTime, nullable=True)  # NULL = pendente
    tentativas = db.Column(db.Integer, default=0, nullable=False)
    ultimo_erro = db.Column(db.Text, nullable=True)


# ─── Comentario (independente de fase) ───────────────────────────────────────

class Comentario(db.Model):
    __tablename__ = "comentarios"
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    projeto_id = db.Column(db.Integer, db.ForeignKey("projetos.projeto_id"), nullable=True) # Mantido opcional para comentários macro
    objeto_id = db.Column(db.Integer, db.ForeignKey("objetos.id"), nullable=True) # Novo vínculo para comentários no objeto
    usuario_id = db.Column(db.Integer, db.ForeignKey("usuarios.id"), nullable=False)
    texto = db.Column(db.Text, nullable=False)
    criado_em = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    # Relacionamentos
    usuario = db.relationship("Usuario")

    def to_dict(self):
        return {
            "id": self.id,
            "projeto_id": self.projeto_id,
            "objeto_id": self.objeto_id,
            "usuario_id": self.usuario_id,
            "autor_nome": self.usuario.nome if self.usuario else "",
            "texto": self.texto,
            "criado_em": self.criado_em.isoformat() if self.criado_em else "",
        }

