import os
from datetime import datetime, date

import click

from flask import Flask, render_template, request, jsonify, session, redirect, url_for, g
from flask_bcrypt import Bcrypt
from apscheduler.schedulers.background import BackgroundScheduler

from config import Config
from models import (
    db, configure_db, Usuario, Funcionario, Funcao, Fase,
    Projeto, Objeto, ObjetoFase, Comentario, EstadoSistema, funcionario_funcao, fase_funcao,
    objeto_fase_funcionario, parse_etapas, serialize_etapas,
)
from auth import get_usuario_logado, requer_login, requer_perfil, requer_perfil_api, get_abas_usuario
from notifications import (
    notificar_atribuicao, notificar_mudanca_fase, notificar_remocao, notificar_comentario,
    notificar_prioridade, notificar_etapa_futura, notificar_devolucao, processar_fila,
)
from sla_checker import verificar_sla_projetos
from prioridades import (
    renumerar_prioridades, definir_ordem, mover_para_posicao, fila_funcionario,
    FilaDesatualizada,
)
from schema import ensure_schema

# ─── App ──────────────────────────────────────────────────────────────────────

app = Flask(__name__)
app.config.from_object(Config)
configure_db(app)
bcrypt = Bcrypt(app)

with app.app_context():
    db.create_all()
    ensure_schema()

# ─── SLA Scheduler ────────────────────────────────────────────────────────────

def _job_sla():
    with app.app_context():
        verificar_sla_projetos()
        processar_fila()


# Obs.: no PythonAnywhere threads não rodam em web apps, então este agendador não
# dispara lá. Use as tarefas agendadas `flask verificar-sla` e `flask processar-emails`.
scheduler = BackgroundScheduler()
scheduler.add_job(
    func=_job_sla,
    trigger="cron",
    hour=Config.SLA_CHECK_HOUR,
    minute=Config.SLA_CHECK_MINUTE,
)
scheduler.start()


# ─── Envio de e-mails depois da resposta ──────────────────────────────────────

def _processar_fila_apos_resposta():
    with app.app_context():
        try:
            processar_fila()
        except Exception as e:  # noqa: BLE001 — envio nunca derruba a requisição
            print(f"[ERRO E-MAIL] Falha ao processar a fila: {e}")


# ─── Versão dos dados (atualização automática das telas) ───────────────────────

_METODOS_QUE_ALTERAM = {"POST", "PUT", "PATCH", "DELETE"}


def versao_atual():
    estado = db.session.get(EstadoSistema, 1)
    return estado.versao if estado else 0


@app.after_request
def _registrar_alteracao(response):
    """Toda alteração bem-sucedida pela API aumenta a versão dos dados; as telas
    abertas percebem na próxima consulta e recarregam."""
    if (request.method in _METODOS_QUE_ALTERAM and request.path.startswith("/api/")
            and response.status_code < 400):
        try:
            db.session.execute(
                db.update(EstadoSistema).where(EstadoSistema.id == 1)
                .values(versao=EstadoSistema.versao + 1)
            )
            db.session.commit()
        except Exception as e:  # noqa: BLE001 — nunca derruba a requisição
            db.session.rollback()
            print(f"[VERSAO] Falha ao registrar alteração: {e}")
    return response


@app.after_request
def _agendar_envio_emails(response):
    """Se a requisição enfileirou e-mails, confirma a fila e envia depois que a
    resposta foi entregue (call_on_close) — o usuário não espera o SMTP/API."""
    if g.pop("despachar_emails", False):
        if response.status_code < 400:
            # Notificações enfileiradas depois do commit da ação ainda estão pendentes
            db.session.commit()
            response.call_on_close(_processar_fila_apos_resposta)
        else:
            db.session.rollback()
    return response


# ─── Arquivos estáticos com versão ────────────────────────────────────────────

@app.context_processor
def _versao_estaticos():
    """estatico("css/style.css") → "/static/css/style.css?v=<modificação do arquivo>".

    A versão muda sempre que o arquivo muda (inclusive após um git pull), então o
    navegador baixa o CSS/JS novo em vez de usar o que está em cache.
    """
    def estatico(caminho):
        try:
            versao = int(os.path.getmtime(os.path.join(app.static_folder, caminho)))
        except OSError:
            versao = 0
        return f"/static/{caminho}?v={versao}"
    return {"estatico": estatico}


# ═══════════════════════════════════════════════════════════════════════════════
#  PÁGINAS
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/")
def index():
    u = get_usuario_logado()
    if u:
        return redirect(url_for("kanban_page"))
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    erro = None
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        senha = request.form.get("senha", "")
        usuario = Usuario.query.filter_by(email=email).first()
        if usuario and usuario.ativo and bcrypt.check_password_hash(usuario.hash_senha, senha):
            session["usuario_id"] = usuario.id
            if usuario.trocar_senha:
                return redirect(url_for("trocar_senha"))
            return redirect(url_for("kanban_page"))
        else:
            erro = "E-mail ou senha incorretos."
    return render_template("login.html", erro=erro)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/trocar-senha", methods=["GET", "POST"])
@requer_login
def trocar_senha():
    u = get_usuario_logado()
    erro = None
    if request.method == "POST":
        nova = request.form.get("nova", "").strip()
        confirma = request.form.get("confirma", "").strip()
        if len(nova) < 6:
            erro = "A senha deve ter ao menos 6 caracteres."
        elif nova != confirma:
            erro = "As senhas não coincidem."
        else:
            u.hash_senha = bcrypt.generate_password_hash(nova).decode("utf-8")
            u.trocar_senha = False
            db.session.commit()
            return redirect(url_for("kanban_page"))
    return render_template("trocar_senha.html", usuario=u, erro=erro)


@app.route("/kanban")
@requer_login
def kanban_page():
    return render_template("kanban.html")


@app.route("/admin")
@requer_perfil("admin", "gestor")
def admin_page():
    return render_template("admin.html")


@app.route("/prioridades")
@requer_perfil("admin", "gestor")
def prioridades_page():
    return render_template("prioridades.html")


# ═══════════════════════════════════════════════════════════════════════════════
#  API: SESSÃO
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/api/versao")
@requer_perfil_api("admin", "gestor", "funcionario")
def api_versao():
    """Versão atual dos dados. Consulta leve, feita pelas telas a cada poucos segundos."""
    return jsonify({"versao": versao_atual()})


@app.route("/api/me")
def api_me():
    u = get_usuario_logado()
    if not u:
        return jsonify({"logado": False}), 401
    return jsonify({
        "logado": True,
        **u.to_dict(),
        "abas": get_abas_usuario(u),
    })


# ═══════════════════════════════════════════════════════════════════════════════
#  API: USUÁRIOS
# ═══════════════════════════════════════════════════════════════════════════════

def vincular_usuarios_funcionarios():
    """Liga cada usuário (login) ao funcionário com o mesmo e-mail, se ainda não
    estiverem ligados. Sem esse vínculo o usuário não vê seus cards nem aprova fases."""
    vinculados = 0
    for f in Funcionario.query.filter(Funcionario.usuario_id.is_(None)).all():
        u = Usuario.query.filter(db.func.lower(Usuario.email) == f.email.lower()).first()
        if u and not u.funcionario:
            f.usuario_id = u.id
            db.session.flush()
            vinculados += 1
    return vinculados


PERFIS = ("admin", "gestor", "funcionario")
SENHA_PADRAO = "Trocar@123"


class ContaConflitante(ValueError):
    pass


def _copiar_dados_para_conta(funcionario):
    """O funcionário é a fonte de nome e e-mail: a conta de login segue os dele."""
    u = funcionario.usuario
    if not u:
        return
    outro = Usuario.query.filter(
        db.func.lower(Usuario.email) == funcionario.email.lower(), Usuario.id != u.id
    ).first()
    if outro:
        raise ContaConflitante(f"Já existe outra conta de acesso com o e-mail {funcionario.email}.")
    u.email = funcionario.email
    u.nome = funcionario.nome


def sincronizar_contas_com_funcionarios():
    """Iguala nome e e-mail de cada conta ao do funcionário ligado (usado no boot)."""
    alteradas = 0
    for f in Funcionario.query.filter(Funcionario.usuario_id.isnot(None)).all():
        u = f.usuario
        if not u or (u.email == f.email and u.nome == f.nome):
            continue
        try:
            _copiar_dados_para_conta(f)
            alteradas += 1
        except ContaConflitante as e:
            print(f"[CONTAS] {f.nome}: {e} Ajuste manualmente.")
    return alteradas


def _definir_acesso(funcionario, ativo, perfil=None):
    """Liga ou desliga o acesso ao sistema de um funcionário.

    Ligar cria a conta (senha padrão, troca obrigatória no 1º login) se ainda não
    existir; desligar só desativa a conta, preservando autoria de comentários.
    """
    if perfil is not None and perfil not in PERFIS:
        raise ContaConflitante("Perfil inválido.")
    u = funcionario.usuario
    if ativo:
        if not u:
            u = Usuario.query.filter(db.func.lower(Usuario.email) == funcionario.email.lower()).first()
            if u and u.funcionario and u.funcionario.id_func != funcionario.id_func:
                raise ContaConflitante(f"O e-mail {funcionario.email} já é o login de {u.funcionario.nome}.")
            if not u:
                u = Usuario(
                    nome=funcionario.nome, email=funcionario.email, perfil=perfil or "funcionario",
                    hash_senha=bcrypt.generate_password_hash(SENHA_PADRAO).decode("utf-8"),
                    trocar_senha=True,
                )
                db.session.add(u)
                db.session.flush()
            funcionario.usuario_id = u.id
            db.session.flush()
        u.ativo = True
        if perfil:
            u.perfil = perfil
        _copiar_dados_para_conta(funcionario)
    elif u:
        me = get_usuario_logado()
        if me and me.id == u.id:
            raise ContaConflitante("Você não pode remover o seu próprio acesso.")
        u.ativo = False
    return u


@app.route("/api/usuarios", methods=["GET"])
@requer_perfil_api("admin")
def api_listar_usuarios():
    usuarios = Usuario.query.all()
    return jsonify([u.to_dict() for u in usuarios])


@app.route("/api/usuarios", methods=["POST"])
@requer_perfil_api("admin")
def api_criar_usuario():
    body = request.get_json()
    nome = body.get("nome", "").strip()
    email = body.get("email", "").strip().lower()
    perfil = body.get("perfil", "funcionario").strip()
    senha = body.get("senha", "Trocar@123").strip()
    if not nome or not email:
        return jsonify({"erro": "Nome e e-mail são obrigatórios"}), 400
    if perfil not in ("admin", "gestor", "funcionario"):
        return jsonify({"erro": "Perfil inválido"}), 400
    if Usuario.query.filter_by(email=email).first():
        return jsonify({"erro": "Usuário já existe"}), 409
    novo = Usuario(
        nome=nome, email=email, perfil=perfil,
        hash_senha=bcrypt.generate_password_hash(senha).decode("utf-8"),
        trocar_senha=True,
    )
    db.session.add(novo)
    db.session.flush()
    vincular_usuarios_funcionarios()  # funcionário com o mesmo e-mail, se existir
    db.session.commit()
    return jsonify(novo.to_dict()), 201


@app.route("/api/usuarios/<int:uid>", methods=["PUT"])
@requer_perfil_api("admin")
def api_editar_usuario(uid):
    u = Usuario.query.get_or_404(uid)
    body = request.get_json()
    if "nome" in body:
        u.nome = body["nome"].strip()
        if u.funcionario:  # um cadastro só: nome vale para os dois
            u.funcionario.nome = u.nome
    if "perfil" in body and body["perfil"] in ("admin", "gestor", "funcionario"):
        u.perfil = body["perfil"]
    if "ativo" in body:
        u.ativo = body["ativo"]
    db.session.commit()
    return jsonify(u.to_dict())


@app.route("/api/usuarios/<int:uid>", methods=["DELETE"])
@requer_perfil_api("admin")
def api_deletar_usuario(uid):
    me = get_usuario_logado()
    if me.id == uid:
        return jsonify({"erro": "Não pode remover a si mesmo"}), 400
    u = Usuario.query.get_or_404(uid)
    db.session.delete(u)
    db.session.commit()
    return jsonify({"ok": True})


@app.route("/api/usuarios/<int:uid>/reset-senha", methods=["POST"])
@requer_perfil_api("admin")
def api_reset_senha(uid):
    u = Usuario.query.get_or_404(uid)
    nova = request.get_json().get("senha", "Trocar@123")
    u.hash_senha = bcrypt.generate_password_hash(nova).decode("utf-8")
    u.trocar_senha = True
    db.session.commit()
    return jsonify({"ok": True})


# ═══════════════════════════════════════════════════════════════════════════════
#  API: FUNCIONÁRIOS
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/api/funcionarios", methods=["GET"])
@requer_perfil_api("admin", "gestor")
def api_listar_funcionarios():
    funcs = Funcionario.query.all()
    return jsonify([f.to_dict() for f in funcs])


@app.route("/api/funcionarios", methods=["POST"])
@requer_perfil_api("admin", "gestor")
def api_criar_funcionario():
    body = request.get_json()
    nome = body.get("nome", "").strip()
    email = body.get("email", "").strip().lower()
    if not nome or not email:
        return jsonify({"erro": "Nome e e-mail são obrigatórios"}), 400
    if Funcionario.query.filter_by(email=email).first():
        return jsonify({"erro": "Funcionário já existe"}), 409
    novo = Funcionario(nome=nome, email=email)
    # Vincular funções se fornecidas
    funcao_ids = body.get("funcao_ids", [])
    if funcao_ids:
        funcoes = Funcao.query.filter(Funcao.id_funcao.in_(funcao_ids)).all()
        novo.funcoes = funcoes
    # Vincular a um usuário se fornecido
    usuario_id = body.get("usuario_id")
    if usuario_id:
        novo.usuario_id = usuario_id
    db.session.add(novo)
    db.session.flush()
    vincular_usuarios_funcionarios()  # usuário (login) com o mesmo e-mail, se existir
    acesso = body.get("acesso")
    try:
        if novo.usuario:
            _copiar_dados_para_conta(novo)
        if acesso is not None:
            if get_usuario_logado().perfil_efetivo != "admin":
                db.session.rollback()
                return jsonify({"erro": "Só administradores definem acesso ao sistema."}), 403
            _definir_acesso(novo, bool(acesso.get("ativo", True)), acesso.get("perfil"))
    except ContaConflitante as e:
        db.session.rollback()
        return jsonify({"erro": str(e)}), 409
    db.session.commit()
    return jsonify(novo.to_dict()), 201


@app.route("/api/funcionarios/<int:fid>", methods=["PUT"])
@requer_perfil_api("admin", "gestor")
def api_editar_funcionario(fid):
    f = Funcionario.query.get_or_404(fid)
    body = request.get_json()
    if "nome" in body:
        f.nome = body["nome"].strip()
    if "email" in body:
        email = body["email"].strip().lower()
        if not email:
            return jsonify({"erro": "E-mail é obrigatório"}), 400
        if Funcionario.query.filter(Funcionario.email == email, Funcionario.id_func != fid).first():
            return jsonify({"erro": "Já existe outro funcionário com este e-mail."}), 409
        f.email = email
    if "funcao_ids" in body:
        funcoes = Funcao.query.filter(Funcao.id_funcao.in_(body["funcao_ids"])).all()
        f.funcoes = funcoes
    if "usuario_id" in body:
        f.usuario_id = body["usuario_id"]
    db.session.flush()
    vincular_usuarios_funcionarios()
    try:
        _copiar_dados_para_conta(f)  # login acompanha nome/e-mail do funcionário
    except ContaConflitante as e:
        db.session.rollback()
        return jsonify({"erro": str(e)}), 409
    db.session.commit()
    return jsonify(f.to_dict())


@app.route("/api/funcionarios/<int:fid>/acesso", methods=["PUT"])
@requer_perfil_api("admin")
def api_acesso_funcionario(fid):
    """Liga/desliga o acesso ao sistema. Body: {"ativo": bool, "perfil": "funcionario|gestor|admin"}."""
    f = Funcionario.query.get_or_404(fid)
    body = request.get_json() or {}
    try:
        _definir_acesso(f, bool(body.get("ativo")), body.get("perfil"))
    except ContaConflitante as e:
        db.session.rollback()
        return jsonify({"erro": str(e)}), 409
    db.session.commit()
    return jsonify(f.to_dict())


@app.route("/api/funcionarios/<int:fid>", methods=["DELETE"])
@requer_perfil_api("admin", "gestor")
def api_deletar_funcionario(fid):
    f = Funcionario.query.get_or_404(fid)
    if f.usuario:
        me = get_usuario_logado()
        if me.id == f.usuario.id:
            return jsonify({"erro": "Você não pode excluir o seu próprio cadastro."}), 400
        f.usuario.ativo = False  # sem funcionário, a conta não deve continuar entrando
    db.session.delete(f)
    db.session.commit()
    return jsonify({"ok": True})


# ═══════════════════════════════════════════════════════════════════════════════
#  API: FUNÇÕES
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/api/funcoes", methods=["GET"])
@requer_perfil_api("admin", "gestor")
def api_listar_funcoes():
    funcoes = Funcao.query.all()
    return jsonify([f.to_dict() for f in funcoes])


@app.route("/api/funcoes", methods=["POST"])
@requer_perfil_api("admin", "gestor")
def api_criar_funcao():
    body = request.get_json()
    nome = body.get("nome", "").strip()
    if not nome:
        return jsonify({"erro": "Nome é obrigatório"}), 400
    if Funcao.query.filter_by(nome_funcao=nome).first():
        return jsonify({"erro": "Função já existe"}), 409
    nova = Funcao(nome_funcao=nome)
    db.session.add(nova)
    db.session.commit()
    return jsonify(nova.to_dict()), 201


@app.route("/api/funcoes/<int:fid>", methods=["PUT"])
@requer_perfil_api("admin", "gestor")
def api_editar_funcao(fid):
    f = Funcao.query.get_or_404(fid)
    body = request.get_json()
    if "nome" in body:
        f.nome_funcao = body["nome"].strip()
    db.session.commit()
    return jsonify(f.to_dict())


@app.route("/api/funcoes/<int:fid>", methods=["DELETE"])
@requer_perfil_api("admin", "gestor")
def api_deletar_funcao(fid):
    f = Funcao.query.get_or_404(fid)
    db.session.delete(f)
    db.session.commit()
    return jsonify({"ok": True})


# ═══════════════════════════════════════════════════════════════════════════════
#  API: FASES
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/api/fases", methods=["GET"])
@requer_perfil_api("admin", "gestor", "funcionario")
def api_listar_fases():
    include_inativas = request.args.get("todas") == "1"
    if include_inativas:
        fases = Fase.query.order_by(Fase.ordem).all()
    else:
        fases = Fase.query.filter(db.or_(Fase.ativa == True, Fase.ativa == None)).order_by(Fase.ordem).all()
    return jsonify([f.to_dict() for f in fases])


@app.route("/api/fases", methods=["POST"])
@requer_perfil_api("admin", "gestor")
def api_criar_fase():
    body = request.get_json()
    nome = body.get("nome", "").strip()
    if not nome:
        return jsonify({"erro": "Nome é obrigatório"}), 400
    max_ordem = db.session.query(db.func.max(Fase.ordem)).scalar() or 0
    nova = Fase(
        nome_fase=nome,
        descricao=body.get("descricao", ""),
        cor=body.get("cor", "#6366f1"),
        ordem=max_ordem + 1,
    )
    # Funções exigidas
    funcao_ids = body.get("funcao_ids", [])
    if funcao_ids:
        funcoes = Funcao.query.filter(Funcao.id_funcao.in_(funcao_ids)).all()
        nova.funcoes_exigidas = funcoes
    db.session.add(nova)
    db.session.commit()
    return jsonify(nova.to_dict()), 201


@app.route("/api/fases/<int:fid>", methods=["PUT"])
@requer_perfil_api("admin", "gestor")
def api_editar_fase(fid):
    f = Fase.query.get_or_404(fid)
    body = request.get_json()
    if "nome" in body:
        f.nome_fase = body["nome"].strip()
    if "descricao" in body:
        f.descricao = body["descricao"]
    if "cor" in body:
        f.cor = body["cor"]
    if "ordem" in body:
        f.ordem = body["ordem"]
    if "funcao_ids" in body:
        funcoes = Funcao.query.filter(Funcao.id_funcao.in_(body["funcao_ids"])).all()
        f.funcoes_exigidas = funcoes
    if "ativa" in body:
        f.ativa = bool(body["ativa"])
    db.session.commit()
    return jsonify(f.to_dict())


@app.route("/api/fases/<int:fid>", methods=["DELETE"])
@requer_perfil_api("admin", "gestor")
def api_deletar_fase(fid):
    f = Fase.query.get_or_404(fid)
    
    # Verificar se a fase possui objetos (módulos) atualmente nela
    em_uso_agora = Objeto.query.filter_by(fase_atual_id=fid).first()
    
    if em_uso_agora:
        return jsonify({"erro": "Não é possível excluir esta fase pois existem cards atualmente nela. Mova os cards primeiro."}), 400
    
    # Verificar se há histórico
    em_historico = ObjetoFase.query.filter_by(id_fase=fid).first()
    
    if em_historico:
        # Soft delete: desativar a fase
        f.ativa = False
        db.session.commit()
        return jsonify({"ok": True, "modo": "desativada", "msg": "Fase desativada (possui histórico). Não aparecerá mais no Kanban."})
    else:
        # Hard delete: sem histórico, pode remover de verdade
        try:
            db.session.execute(fase_funcao.delete().where(fase_funcao.c.id_fase == fid))
            db.session.delete(f)
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            return jsonify({"erro": f"Erro ao excluir fase: {str(e)}"}), 500
        return jsonify({"ok": True, "modo": "excluida"})


@app.route("/api/fases/reordenar", methods=["POST"])
@requer_perfil_api("admin", "gestor")
def api_reordenar_fases():
    body = request.get_json()
    ordem = body.get("ordem", [])  # [fase_id, fase_id, ...]
    for i, fase_id in enumerate(ordem):
        fase = db.session.get(Fase, fase_id)
        if fase:
            fase.ordem = i
    db.session.commit()
    return jsonify({"ok": True})


@app.route("/api/fases/reordenar-objetos", methods=["POST"])
@requer_perfil_api("admin")
def api_reordenar_objetos():
    body = request.get_json()
    ordem = body.get("ordem", [])  # [objeto_id, objeto_id, ...]
    for i, oid in enumerate(ordem):
        o = db.session.get(Objeto, oid)
        if o:
            o.ordem_kanban = i
    db.session.commit()
    return jsonify({"ok": True})


# ═══════════════════════════════════════════════════════════════════════════════
#  API: PROJETOS & OBJETOS
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/api/projetos", methods=["GET"])
@requer_perfil_api("admin", "gestor", "funcionario")
def api_listar_projetos():
    projetos = Projeto.query.all()
    return jsonify([p.to_dict() for p in projetos])

@app.route("/api/projetos/<int:pid>", methods=["GET"])
@requer_perfil_api("admin", "gestor", "funcionario")
def api_detalhe_projeto(pid):
    p = Projeto.query.get_or_404(pid)
    return jsonify(p.to_dict(include_historico=True))

@app.route("/api/projetos", methods=["POST"])
@requer_perfil_api("admin", "gestor")
def api_criar_projeto():
    body = request.get_json()
    os_code = body.get("os", "").strip()
    if not os_code:
        return jsonify({"erro": "OS é obrigatório"}), 400
    if Projeto.query.filter_by(os=os_code).first():
        return jsonify({"erro": "OS já existe"}), 409
    
    data_limite = body.get("data_limite")
    if not data_limite:
        return jsonify({"erro": "Data limite é obrigatória"}), 400

    objetos_data = body.get("objetos", [])
    if not objetos_data:
        return jsonify({"erro": "Ao menos 1 módulo (objeto) é obrigatório."}), 400
    if len(objetos_data) > 6:
        return jsonify({"erro": "Limite máximo de 6 módulos (objetos) por OS."}), 400

    novo_proj = Projeto(
        os=os_code,
        nome=body.get("nome", "").strip(),
        cliente=body.get("cliente", ""),
        solicitante=body.get("solicitante", ""),
        descricao=body.get("descricao", ""),
        comentario=body.get("comentario", ""),
        data_limite=date.fromisoformat(data_limite),
        responsavel_id=body.get("responsavel_id"),
    )
    db.session.add(novo_proj)
    db.session.flush()

    atribuidos = []
    for obj_data in objetos_data:
        dados = {**obj_data, "nome": (obj_data.get("nome") or "").strip() or "Módulo 1"}
        try:
            objeto, fase_ativa, funcionario = _criar_modulo(novo_proj, dados)
        except RoadmapInvalido as e:
            db.session.rollback()
            return jsonify({"erro": f"Módulo '{dados['nome']}': {e}"}), 400
        if funcionario:
            atribuidos.append((funcionario, fase_ativa, objeto))

    db.session.commit()
    for funcionario, fase_ativa, objeto in atribuidos:
        notificar_atribuicao(funcionario, novo_proj, fase_ativa.fase, objeto)
    for obj in novo_proj.objetos:
        _notificar_roadmap(obj, [])
    return jsonify(novo_proj.to_dict()), 201


@app.route("/api/projetos/<int:pid>", methods=["PUT"])
@requer_perfil_api("admin", "gestor")
def api_editar_projeto(pid):
    p = Projeto.query.get_or_404(pid)
    body = request.get_json()
    for field in ("os", "nome", "cliente", "solicitante", "descricao", "comentario"):
        if field in body:
            setattr(p, field, body[field].strip() if isinstance(body[field], str) else body[field])
    if "data_limite" in body:
        p.data_limite = date.fromisoformat(body["data_limite"])
    if "responsavel_id" in body:
        p.responsavel_id = body["responsavel_id"]
    db.session.commit()
    return jsonify(p.to_dict())

@app.route("/api/projetos/<int:pid>", methods=["DELETE"])
@requer_perfil_api("admin")
def api_deletar_projeto(pid):
    """Exclui a OS com todos os módulos, histórico de fases e comentários.

    Body: {"os": "<código da OS>"} — confirmação obrigatória, porque não há volta.
    """
    p = Projeto.query.get_or_404(pid)
    body = request.get_json(silent=True) or {}
    if (body.get("os") or "").strip() != p.os:
        return jsonify({"erro": "Confirme digitando o código exato da OS."}), 400

    objeto_ids = [o.id for o in p.objetos]
    afetados = _funcionarios_com_trabalho_atual(objeto_ids)
    # Comentários apontam para a OS e os módulos (FK): saem antes, senão o MySQL recusa
    Comentario.query.filter(db.or_(
        Comentario.projeto_id == pid,
        Comentario.objeto_id.in_(objeto_ids) if objeto_ids else db.false(),
    )).delete(synchronize_session=False)
    db.session.delete(p)
    renumerar_prioridades(*afetados)
    db.session.commit()
    return jsonify({"ok": True, "modulos_excluidos": len(objeto_ids)})


# ═══════════════════════════════════════════════════════════════════════════════
#  Roadmap (etapas pré-definidas): validação
# ═══════════════════════════════════════════════════════════════════════════════

class RoadmapInvalido(ValueError):
    pass


def _data_iso_ou_none(valor, rotulo):
    if not valor:
        return None
    try:
        return date.fromisoformat(str(valor)).isoformat()
    except ValueError:
        raise RoadmapInvalido(f"{rotulo}: data inválida ({valor}).")


def datas_do_modulo(data_inicio_str, data_limite):
    """Converte e valida a data de início prevista do módulo (opcional, <= data limite)."""
    data_inicio = date.fromisoformat(_data_iso_ou_none(data_inicio_str, "Início previsto")) if data_inicio_str else None
    if data_inicio and data_limite and data_inicio > data_limite:
        raise RoadmapInvalido("O início previsto do módulo não pode ser depois da data limite.")
    return data_inicio


def normalizar_etapas(etapas):
    """Valida e padroniza a lista de etapas recebida da UI.

    Cada etapa precisa de uma fase existente; o funcionário (opcional) precisa
    existir e ter uma das funções exigidas pela fase.
    """
    if etapas is None:
        return None
    if not isinstance(etapas, list):
        raise RoadmapInvalido("O roadmap deve ser uma lista de etapas.")

    resultado = []
    for i, etapa in enumerate(etapas, start=1):
        if not isinstance(etapa, dict):
            raise RoadmapInvalido(f"Etapa {i}: formato inválido.")
        try:
            fase_id = int(etapa.get("fase_id") or 0)
        except (TypeError, ValueError):
            fase_id = 0
        fase = db.session.get(Fase, fase_id) if fase_id else None
        if not fase:
            raise RoadmapInvalido(f"Etapa {i}: selecione uma fase válida.")

        func_id = etapa.get("funcionario_id") or None
        if func_id:
            try:
                func = db.session.get(Funcionario, int(func_id))
            except (TypeError, ValueError):
                func = None
            if not func:
                raise RoadmapInvalido(f"Etapa {i}: funcionário não encontrado.")
            if fase.funcoes_exigidas:
                exigidas = {f.id_funcao for f in fase.funcoes_exigidas}
                if not exigidas.intersection(f.id_funcao for f in func.funcoes):
                    nomes = ", ".join(f.nome_funcao for f in fase.funcoes_exigidas)
                    raise RoadmapInvalido(
                        f"Etapa {i} ({fase.nome_fase}): {func.nome} não possui as funções exigidas ({nomes})."
                    )
            func_id = func.id_func

        data_inicio = _data_iso_ou_none(etapa.get("data_inicio"), f"Etapa {i}")
        data_limite = _data_iso_ou_none(etapa.get("data_limite"), f"Etapa {i}")
        if data_inicio and data_limite and data_inicio > data_limite:
            raise RoadmapInvalido(f"Etapa {i} ({fase.nome_fase}): o início previsto é depois do prazo previsto.")

        resultado.append({
            "fase_id": fase.id_fase,
            "data_inicio": data_inicio,
            "data_limite": data_limite,
            "funcionario_id": func_id,
        })
    return resultado


def _validar_elegivel(funcionario, fase, rotulo):
    """O funcionário precisa ter uma das funções exigidas pela fase (se houver)."""
    if fase.funcoes_exigidas:
        exigidas = {f.id_funcao for f in fase.funcoes_exigidas}
        if not exigidas.intersection(f.id_funcao for f in funcionario.funcoes):
            nomes = ", ".join(f.nome_funcao for f in fase.funcoes_exigidas)
            raise RoadmapInvalido(f"{rotulo} ({fase.nome_fase}): {funcionario.nome} não possui as funções exigidas ({nomes}).")


def _criar_modulo(projeto, dados):
    """Cria um módulo (Objeto) com roadmap e a fase inicial em andamento.

    O funcionário da fase inicial (`funcionario_id`; `responsavel_id` é aceito por
    compatibilidade) é colocado na equipe da fase — entra na fila de prioridades
    dele e vê o card como atual —, igual ao que já acontece nas fases seguintes.
    Retorna (objeto, fase_ativa, funcionario_atribuido). Levanta RoadmapInvalido.
    """
    fase = None
    fase_id = dados.get("fase_id") or None
    if fase_id:
        fase = db.session.get(Fase, int(fase_id))
        if not fase or fase.ativa == False:
            raise RoadmapInvalido("Fase inicial inválida ou desativada.")

    data_limite_str = _data_iso_ou_none(dados.get("data_limite"), "Data limite do módulo")
    data_limite = date.fromisoformat(data_limite_str) if data_limite_str else projeto.data_limite
    data_inicio = datas_do_modulo(dados.get("data_inicio"), data_limite)
    etapas = normalizar_etapas(dados.get("etapas_pre_definidas")) or []

    # A fase inicial é SEMPRE a primeira etapa do roadmap
    if fase and (not etapas or etapas[0]["fase_id"] != fase.id_fase):
        etapas.insert(0, {
            "fase_id": fase.id_fase,
            "data_inicio": data_inicio.isoformat() if data_inicio else None,
            "data_limite": data_limite_str,
            "funcionario_id": None,
        })

    funcionario = None
    func_id = dados.get("funcionario_id") or dados.get("responsavel_id") or (etapas[0]["funcionario_id"] if fase else None)
    if func_id:
        funcionario = db.session.get(Funcionario, int(func_id))
        if not funcionario:
            raise RoadmapInvalido("Funcionário da fase inicial não encontrado.")
        if fase:
            _validar_elegivel(funcionario, fase, "Fase inicial")
            etapas[0]["funcionario_id"] = funcionario.id_func

    objeto = Objeto(
        projeto_id=projeto.projeto_id,
        nome=(dados.get("nome") or "").strip(),
        descricao=dados.get("descricao") or "",
        data_limite=data_limite,
        data_inicio=data_inicio,
        responsavel_id=funcionario.id_func if funcionario else projeto.responsavel_id,
        fase_atual_id=fase.id_fase if fase else None,
        etapas_pre_definidas=serialize_etapas(etapas) if etapas else None,
    )
    db.session.add(objeto)
    db.session.flush()

    fase_ativa = None
    if fase:
        # Prazo da fase inicial: o informado, senão o da 1ª etapa, senão o do módulo
        prazo_str = dados.get("fase_data_limite") or etapas[0].get("data_limite")
        fase_ativa = ObjetoFase(
            objeto_id=objeto.id,
            id_fase=fase.id_fase,
            responsavel_fase_id=objeto.responsavel_id,
            data_limite=date.fromisoformat(prazo_str) if prazo_str else data_limite,
        )
        db.session.add(fase_ativa)
        db.session.flush()
        if funcionario:
            fase_ativa.funcionarios.append(funcionario)
            renumerar_prioridades(funcionario.id_func)  # entra no fim da fila

    return objeto, fase_ativa, (funcionario if fase_ativa else None)


def validar_roadmap_editado(objeto, novas_etapas):
    """Garante que a edição não reescreve o passado.

    As etapas já cumpridas e a fase da etapa atual (até indice_fase_atual)
    precisam continuar iguais e na mesma posição: o cálculo da próxima fase
    depende delas. Na etapa atual, funcionário e datas podem mudar (o funcionário
    novo é aplicado à fase em andamento). Etapas futuras novas não podem usar
    fases desativadas.
    """
    if objeto.concluido_em:
        raise RoadmapInvalido("Este módulo já foi concluído. Reabra o módulo para alterar o roadmap.")
    antigas = parse_etapas(objeto.etapas_pre_definidas)
    idx = objeto.calcular_indice_fase_atual() if objeto.fase_atual_id and antigas else -1

    if idx >= 0:
        travadas = [e["fase_id"] for e in antigas[:idx + 1]]
        if [e["fase_id"] for e in novas_etapas[:idx + 1]] != travadas:
            raise RoadmapInvalido(
                "As etapas já cumpridas e a fase da etapa atual não podem ser alteradas, removidas ou reordenadas."
            )
        # Etapas cumpridas ficam como estavam; na atual, só funcionário e datas mudam
        atual = novas_etapas[idx]
        novas_etapas[:idx] = antigas[:idx]
        novas_etapas[idx] = {
            **antigas[idx],
            "funcionario_id": atual.get("funcionario_id"),
            "data_inicio": atual.get("data_inicio"),
            "data_limite": atual.get("data_limite"),
        }

    for i, etapa in enumerate(novas_etapas[idx + 1:], start=idx + 2):
        fase = db.session.get(Fase, etapa["fase_id"])
        if fase.ativa == False:
            raise RoadmapInvalido(f"Etapa {i}: a fase '{fase.nome_fase}' está desativada.")
    return novas_etapas


def _sincronizar_etapa_atual(objeto, antiga, nova):
    """Aplica na fase em andamento o funcionário e o prazo da etapa atual.

    Se o funcionário mudou, o anterior sai da equipe; o da etapa entra (também
    quando já era o mesmo mas não estava na equipe — módulos criados antes de a
    fase inicial ser atribuída). Retorna o funcionário que entrou na fase, se houver.
    """
    fase_ativa = ObjetoFase.query.filter_by(objeto_id=objeto.id, data_saida=None).first()
    if not fase_ativa or antiga is None or nova is None:
        return None

    afetados, entrou = set(), None
    antigo_id, novo_id = antiga.get("funcionario_id"), nova.get("funcionario_id")
    if antigo_id and antigo_id != novo_id:
        antigo = db.session.get(Funcionario, antigo_id)
        if antigo and antigo in fase_ativa.funcionarios:
            fase_ativa.funcionarios.remove(antigo)
            afetados.add(antigo_id)
    if novo_id:
        novo = db.session.get(Funcionario, novo_id)
        if novo and novo not in fase_ativa.funcionarios:
            fase_ativa.funcionarios.append(novo)
            afetados.add(novo_id)
            entrou = novo
        if novo:
            fase_ativa.responsavel_fase_id = novo.id_func
            objeto.responsavel_id = novo.id_func

    if nova.get("data_limite") and nova.get("data_limite") != antiga.get("data_limite"):
        fase_ativa.data_limite = date.fromisoformat(nova["data_limite"])

    renumerar_prioridades(*afetados)
    return entrou


def _concluir_modulo(objeto):
    """Encerra a fase em andamento e marca o módulo como concluído. Faz commit."""
    fase_ativa = ObjetoFase.query.filter_by(objeto_id=objeto.id, data_saida=None).first()
    agora = datetime.utcnow()
    equipe = []
    if fase_ativa:
        fase_ativa.data_saida = agora
        equipe = [f.id_func for f in fase_ativa.funcionarios]
    objeto.concluido_em = agora
    renumerar_prioridades(*equipe)  # o trabalho sai da fila de quem estava na fase
    db.session.commit()


def _notificar_roadmap(objeto, etapas_antes):
    """Avisa quem passou a estar pré-definido em alguma etapa futura do roadmap."""
    etapas = parse_etapas(objeto.etapas_pre_definidas)
    idx = objeto.calcular_indice_fase_atual() if objeto.fase_atual_id else -1
    ja_estavam = {(e["fase_id"], e.get("funcionario_id")) for e in etapas_antes}
    avisados = set()
    for etapa in etapas[idx + 1:]:
        chave = (etapa["fase_id"], etapa.get("funcionario_id"))
        if not chave[1] or chave in ja_estavam or chave in avisados:
            continue
        avisados.add(chave)
        func = db.session.get(Funcionario, chave[1])
        fase = db.session.get(Fase, chave[0])
        if func and fase:
            notificar_etapa_futura(func, objeto, fase, etapa)


# ═══════════════════════════════════════════════════════════════════════════════
#  API: OBJETOS (Cards Individuais)
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/api/objetos/<int:oid>", methods=["GET"])
@requer_perfil_api("admin", "gestor", "funcionario")
def api_detalhe_objeto(oid):
    o = Objeto.query.get_or_404(oid)
    return jsonify(o.to_dict(include_historico=True))


@app.route("/api/objetos/<int:oid>", methods=["PUT"])
@requer_perfil_api("admin", "gestor")
def api_editar_objeto(oid):
    o = Objeto.query.get_or_404(oid)
    body = request.get_json()
    if "nome" in body:
        o.nome = body["nome"].strip()
    if "descricao" in body:
        o.descricao = body["descricao"].strip()
    try:
        if "data_limite" in body and body["data_limite"]:
            o.data_limite = date.fromisoformat(body["data_limite"])
        if "data_inicio" in body:
            o.data_inicio = datas_do_modulo(body["data_inicio"], o.data_limite)
        elif o.data_inicio and o.data_limite and o.data_inicio > o.data_limite:
            raise RoadmapInvalido("O início previsto do módulo não pode ser depois da data limite.")
    except ValueError as e:
        db.session.rollback()
        return jsonify({"erro": str(e) if isinstance(e, RoadmapInvalido) else "Data limite inválida."}), 400
    if "responsavel_id" in body:
        o.responsavel_id = body["responsavel_id"]
    entrou_na_fase = None
    if "etapas_pre_definidas" in body:
        try:
            antigas = parse_etapas(o.etapas_pre_definidas)
            idx = o.calcular_indice_fase_atual() if o.fase_atual_id and antigas else -1
            etapas = normalizar_etapas(body["etapas_pre_definidas"]) or []
            etapas = validar_roadmap_editado(o, etapas)
        except RoadmapInvalido as e:
            db.session.rollback()
            return jsonify({"erro": str(e)}), 400
        etapas_antes = parse_etapas(o.etapas_pre_definidas)
        o.etapas_pre_definidas = serialize_etapas(etapas)
        if idx >= 0:
            # Funcionário/prazo da etapa atual valem para a fase em andamento
            entrou_na_fase = _sincronizar_etapa_atual(o, antigas[idx], etapas[idx])
    else:
        etapas_antes = None

    db.session.commit()
    if entrou_na_fase:
        notificar_atribuicao(entrou_na_fase, o.projeto, o.fase_atual, o)
    if etapas_antes is not None:
        _notificar_roadmap(o, etapas_antes)
    return jsonify(o.to_dict())


@app.route("/api/projetos/<int:pid>/objetos", methods=["POST"])
@requer_perfil_api("admin", "gestor")
def api_criar_objeto(pid):
    p = Projeto.query.get_or_404(pid)
    
    if p.objetos.count() >= 6:
        return jsonify({"erro": "Limite máximo de 6 objetos por projeto atingido."}), 400

    body = request.get_json()
    nome = body.get("nome", "").strip()
    if not nome:
        return jsonify({"erro": "Nome do módulo é obrigatório"}), 400
        
    try:
        novo_obj, fase_ativa, funcionario = _criar_modulo(p, {**body, "nome": nome})
    except RoadmapInvalido as e:
        db.session.rollback()
        return jsonify({"erro": str(e)}), 400

    db.session.commit()
    if funcionario:
        notificar_atribuicao(funcionario, p, fase_ativa.fase, novo_obj)
    _notificar_roadmap(novo_obj, [])
    return jsonify(novo_obj.to_dict()), 201


@app.route("/api/objetos/<int:oid>", methods=["DELETE"])
@requer_perfil_api("admin", "gestor")
def api_deletar_objeto(oid):
    o = Objeto.query.get_or_404(oid)
    # Verifica se é o único objeto da OS. Se sim, não deve permitir (ou excluir a OS toda)
    if o.projeto.objetos.count() <= 1:
        return jsonify({"erro": "Não é possível excluir o único módulo de uma OS. Exclua a OS inteira."}), 400

    afetados = _funcionarios_com_trabalho_atual([o.id])
    # Comentários do módulo continuam na OS (evita violar a FK comentarios.objeto_id)
    Comentario.query.filter_by(objeto_id=oid).update(
        {"objeto_id": None, "projeto_id": o.projeto_id}, synchronize_session=False
    )
    db.session.delete(o)
    renumerar_prioridades(*afetados)
    db.session.commit()
    return jsonify({"ok": True})


# ═══════════════════════════════════════════════════════════════════════════════
#  API: KANBAN — Mover objeto entre fases
# ═══════════════════════════════════════════════════════════════════════════════

def _etapa_do_roadmap_para(objeto, fase_id):
    """Etapa do roadmap que corresponde a mover o card para `fase_id`: a próxima
    ocorrência depois da etapa atual; se não houver (retrabalho), a mais recente antes."""
    etapas = parse_etapas(objeto.etapas_pre_definidas)
    if not etapas:
        return None
    idx = objeto.calcular_indice_fase_atual() if objeto.fase_atual_id else -1
    for etapa in etapas[idx + 1:]:
        if etapa["fase_id"] == fase_id:
            return etapa
    for etapa in reversed(etapas[:idx + 1]):
        if etapa["fase_id"] == fase_id:
            return etapa
    return None


def _abrir_fase(objeto, fase_id, etapa=None, data_limite=None, responsavel_id=None, prazo_padrao_modulo=True):
    """Encerra a fase em andamento e abre `fase_id` (não faz commit).

    Se a etapa do roadmap tiver funcionário, ele entra na equipe da fase nova e
    vira o responsável. Prazo: o informado > o da etapa > o do módulo (se
    `prazo_padrao_modulo`). Usada tanto pelo "Concluído" quanto por mover/arrastar.
    """
    fase_ativa = ObjetoFase.query.filter_by(objeto_id=objeto.id, data_saida=None).first()
    afetados = []
    if fase_ativa:
        fase_ativa.data_saida = datetime.utcnow()
        afetados = [f.id_func for f in fase_ativa.funcionarios]  # liberam a posição na fila

    if data_limite is None and etapa and etapa.get("data_limite"):
        try:
            data_limite = date.fromisoformat(etapa["data_limite"])
        except (ValueError, TypeError):
            data_limite = None
    if data_limite is None and prazo_padrao_modulo:
        data_limite = objeto.data_limite

    funcionario = None
    if etapa and etapa.get("funcionario_id"):
        funcionario = db.session.get(Funcionario, etapa["funcionario_id"])
    novo_responsavel = responsavel_id or (funcionario.id_func if funcionario else None)

    of = ObjetoFase(
        objeto_id=objeto.id,
        id_fase=fase_id,
        responsavel_fase_id=novo_responsavel or objeto.responsavel_id,
        data_limite=data_limite,
    )
    db.session.add(of)
    objeto.fase_atual_id = fase_id
    if novo_responsavel:
        objeto.responsavel_id = novo_responsavel
    db.session.flush()
    if funcionario:
        of.funcionarios.append(funcionario)  # entra no fim da fila
        afetados.append(funcionario.id_func)
    renumerar_prioridades(*afetados)
    return of


@app.route("/api/objetos/<int:oid>/mover-fase", methods=["POST"])
@requer_perfil_api("admin", "gestor")
def api_mover_fase(oid):
    o = Objeto.query.get_or_404(oid)
    body = request.get_json()
    nova_fase_id = body.get("fase_id")
    if not nova_fase_id:
        return jsonify({"erro": "fase_id é obrigatório"}), 400
    nova_fase = Fase.query.get_or_404(nova_fase_id)
    if nova_fase.ativa == False:
        return jsonify({"erro": "Esta fase está desativada e não pode receber novos cards."}), 400
    if o.concluido_em:
        return jsonify({"erro": "Este módulo já foi concluído. Reabra o módulo para movê-lo."}), 400
    
    data_limite_fase_str = body.get("data_limite_fase")
    data_limite_fase = date.fromisoformat(data_limite_fase_str) if data_limite_fase_str else None

    # Mover para uma fase do roadmap aplica o funcionário e o prazo daquela etapa
    etapa = _etapa_do_roadmap_para(o, nova_fase.id_fase)
    of = _abrir_fase(
        o, nova_fase.id_fase, etapa,
        data_limite=data_limite_fase,
        responsavel_id=body.get("responsavel_fase_id"),
        prazo_padrao_modulo=False,
    )
    db.session.commit()
    
    # Notificar equipe da nova fase
    if of.funcionarios:
        notificar_mudanca_fase(o.projeto, o, nova_fase, of.funcionarios)
    return jsonify(o.to_dict())


@app.route("/api/objetos/<int:oid>/concluir-fase", methods=["POST"])
@requer_perfil_api("admin", "gestor", "funcionario")
def api_concluir_fase(oid):
    o = Objeto.query.get_or_404(oid)
    u = get_usuario_logado()
    if o.concluido_em:
        return jsonify({"erro": "Este módulo já foi concluído."}), 400
    etapas_list = parse_etapas(o.etapas_pre_definidas)
    fase_ativa = ObjetoFase.query.filter_by(objeto_id=oid, data_saida=None).first()

    # Se é funcionário, redirecionar para a lógica de aprovação
    if u.perfil_efetivo == "funcionario":
        if not fase_ativa:
            return jsonify({"erro": "Nenhuma fase ativa para este módulo."}), 400
        return _aprovar_fase_funcionario(fase_ativa, u, o)

    # Admin/Gestor: avança direto (override); na última etapa, conclui o módulo
    if etapas_list and o.has_proxima_etapa():
        return _executar_mover_proxima_fase(o, etapas_list)
    if not fase_ativa:
        return jsonify({"erro": "Nenhuma fase ativa para este módulo."}), 400
    _concluir_modulo(o)
    return jsonify({**o.to_dict(), "concluido": True})


def _executar_mover_proxima_fase(o, etapas_list):
    """Lógica central de movimentação para a próxima fase do fluxo pré-definido."""
    etapas_ids = [e["fase_id"] for e in etapas_list]
    oid = o.id

    fase_atual = o.fase_atual_id
    proxima_idx = None
    
    if fase_atual is None:
        proxima_idx = 0
    else:
        idx = o.calcular_indice_fase_atual()
        if idx != -1:
            if idx + 1 < len(etapas_list):
                proxima_idx = idx + 1
            else:
                return jsonify({"erro": "Esta já é a última fase do fluxo pré-definido."}), 400
        else:
            proxima_idx = 0
            
    proxima_etapa = etapas_list[proxima_idx]
    proxima_fase_id = proxima_etapa["fase_id"]
    
    nova_fase = Fase.query.get_or_404(proxima_fase_id)
    if nova_fase.ativa == False:
        return jsonify({"erro": "A próxima fase do fluxo está desativada."}), 400

    # Equipe anterior libera a posição; funcionário pré-definido entra no fim da fila
    of = _abrir_fase(o, proxima_fase_id, proxima_etapa)
    db.session.commit()
    
    # Notificar equipe da nova fase
    if of.funcionarios:
        notificar_mudanca_fase(o.projeto, o, nova_fase, of.funcionarios)
    return jsonify(o.to_dict())


# ═══════════════════════════════════════════════════════════════════════════════
#  API: Atribuir funcionários a uma fase do objeto
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/api/objeto-fase/<int:of_id>/atribuir", methods=["POST"])
@requer_perfil_api("admin", "gestor")
def api_atribuir_funcionario(of_id):
    of = ObjetoFase.query.get_or_404(of_id)
    body = request.get_json()
    func_id = body.get("funcionario_id")
    if not func_id:
        return jsonify({"erro": "funcionario_id é obrigatório"}), 400
    funcionario = Funcionario.query.get_or_404(func_id)
    fase = db.session.get(Fase, of.id_fase)
    # Validar: funcionário deve ter uma das funções exigidas pela fase
    if fase and fase.funcoes_exigidas:
        funcoes_func = {f.id_funcao for f in funcionario.funcoes}
        funcoes_fase = {f.id_funcao for f in fase.funcoes_exigidas}
        if not funcoes_func.intersection(funcoes_fase):
            nomes_exigidas = ", ".join([f.nome_funcao for f in fase.funcoes_exigidas])
            return jsonify({
                "erro": f"O funcionário '{funcionario.nome}' não possui as funções exigidas por esta fase. Funções necessárias: {nomes_exigidas}"
            }), 400
    # Verificar se já está atribuído
    if funcionario in of.funcionarios:
        return jsonify({"erro": "Funcionário já atribuído a esta fase"}), 409
    of.funcionarios.append(funcionario)
    if of.data_saida is None:
        renumerar_prioridades(funcionario.id_func)  # entra no fim da fila
    db.session.commit()
    # Notificar
    objeto = db.session.get(Objeto, of.objeto_id)
    notificar_atribuicao(funcionario, objeto.projeto, fase, objeto)
    return jsonify(of.to_dict())


@app.route("/api/objeto-fase/<int:of_id>/remover", methods=["POST"])
@requer_perfil_api("admin", "gestor")
def api_remover_funcionario_fase(of_id):
    of = ObjetoFase.query.get_or_404(of_id)
    body = request.get_json()
    func_id = body.get("funcionario_id")
    funcionario = Funcionario.query.get_or_404(func_id)
    if funcionario in of.funcionarios:
        of.funcionarios.remove(funcionario)
        renumerar_prioridades(funcionario.id_func)
        if of.data_saida is None:
            notificar_remocao(funcionario, of.objeto.projeto, of.fase, of.objeto)
        db.session.commit()
        
        # Após remoção, verificar se todos os restantes já aprovaram
        # e se há fluxo pré-definido para auto-mover
        # (equipe vazia não conta como "todos aprovaram": a fase ficaria sem ninguém)
        if of.data_saida is None and of.funcionarios and of.todos_aprovaram():
            objeto = db.session.get(Objeto, of.objeto_id)
            if objeto:
                etapas_list = parse_etapas(objeto.etapas_pre_definidas)
                if etapas_list and objeto.has_proxima_etapa():
                    result = _executar_mover_proxima_fase(objeto, etapas_list)
                    return result
                _concluir_modulo(objeto)
    
    return jsonify(of.to_dict())


# ═══════════════════════════════════════════════════════════════════════════════
#  API: Aprovar fase (dupla aprovação)
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/api/objeto-fase/<int:of_id>/aprovar", methods=["POST"])
@requer_perfil_api("admin", "gestor", "funcionario")
def api_aprovar_fase(of_id):
    """Registra a aprovação individual de um funcionário na fase ativa."""
    of = ObjetoFase.query.get_or_404(of_id)
    u = get_usuario_logado()
    
    if of.data_saida is not None:
        return jsonify({"erro": "Esta fase já foi encerrada."}), 400
    
    return _aprovar_fase_funcionario(of, u, None)


def _aprovar_fase_funcionario(fase_ativa, usuario, objeto):
    """Lógica de aprovação de um funcionário em uma fase."""
    # Identificar o funcionário vinculado ao usuário
    funcionario = usuario.funcionario
    if not funcionario:
        return jsonify({"erro": "Seu usuário não está vinculado a um funcionário."}), 400
    
    # Verificar se está atribuído à fase
    if funcionario not in fase_ativa.funcionarios:
        return jsonify({"erro": "Você não está atribuído a esta fase."}), 403
    
    # Verificar se já aprovou
    if fase_ativa.funcionario_ja_aprovou(funcionario.id_func):
        return jsonify({"erro": "Você já aprovou esta fase."}), 409
    
    # Registrar aprovação
    db.session.execute(
        objeto_fase_funcionario.update().where(
            db.and_(
                objeto_fase_funcionario.c.id_objeto_fase == fase_ativa.id,
                objeto_fase_funcionario.c.id_funcionario == funcionario.id_func,
            )
        ).values(aprovado_em=datetime.utcnow())
    )
    # Trabalho aprovado deixa de ocupar posição na fila do funcionário
    renumerar_prioridades(funcionario.id_func)
    db.session.commit()
    
    # Buscar o objeto se não fornecido
    if objeto is None:
        objeto = db.session.get(Objeto, fase_ativa.objeto_id)
    
    # Verificar se todos aprovaram
    if fase_ativa.todos_aprovaram():
        etapas_list = parse_etapas(objeto.etapas_pre_definidas)
        if etapas_list and objeto.has_proxima_etapa():
            result = _executar_mover_proxima_fase(objeto, etapas_list)
            # Parse a resposta JSON para adicionar info de aprovação
            return jsonify({
                "aprovado": True,
                "movido": True,
                "objeto": objeto.to_dict(),
            })
        else:
            # Última etapa aprovada por todos: o módulo está concluído
            _concluir_modulo(objeto)
            return jsonify({
                "aprovado": True,
                "movido": False,
                "concluido": True,
                "objeto": objeto.to_dict(),
            })
    
    # Aprovação parcial
    aprovados, total = fase_ativa.total_aprovacoes()
    return jsonify({
        "aprovado": True,
        "movido": False,
        "total_aprovacoes": f"{aprovados}/{total}",
        "objeto": objeto.to_dict(),
    })


@app.route("/api/objetos/<int:oid>/devolver", methods=["POST"])
@requer_perfil_api("admin", "gestor", "funcionario")
def api_devolver_fase(oid):
    """Devolve o card para a fase anterior (etapa anterior do roadmap), com motivo obrigatório.

    Quem está na fase atual (ou admin/gestor) devolve quando o trabalho da fase
    anterior precisa ser refeito. A equipe da fase anterior volta a ser a equipe,
    com as aprovações zeradas, e recebe o motivo por e-mail. O motivo também fica
    registrado como comentário do card. Body: {"motivo": str, "data_limite": "AAAA-MM-DD" (opcional)}.
    """
    o = Objeto.query.get_or_404(oid)
    u = get_usuario_logado()
    body = request.get_json(silent=True) or {}
    motivo = (body.get("motivo") or "").strip()
    if not motivo:
        return jsonify({"erro": "Explique o motivo da devolução."}), 400
    if o.concluido_em:
        return jsonify({"erro": "Este módulo já foi concluído. Reabra o módulo para devolvê-lo."}), 400
    fase_ativa = ObjetoFase.query.filter_by(objeto_id=oid, data_saida=None).first()
    if not fase_ativa:
        return jsonify({"erro": "Este módulo não está em nenhuma fase no momento."}), 400
    if u.perfil_efetivo == "funcionario":
        if not u.funcionario or u.funcionario not in fase_ativa.funcionarios:
            return jsonify({"erro": "Só quem está na fase atual pode devolver o card."}), 403
    destino = o.fase_anterior()
    if not destino or not destino.fase:
        return jsonify({"erro": "Este card está na primeira etapa; não há fase anterior para devolver."}), 400
    try:
        prazo = date.fromisoformat(body["data_limite"]) if body.get("data_limite") else None
    except ValueError:
        return jsonify({"erro": "Prazo inválido."}), 400

    fase_origem, fase_destino = fase_ativa.fase, destino.fase
    equipe_saindo = [f.id_func for f in fase_ativa.funcionarios]
    equipe_voltando = destino.equipe

    fase_ativa.data_saida = datetime.utcnow()
    nova = ObjetoFase(
        objeto_id=o.id,
        id_fase=fase_destino.id_fase,
        responsavel_fase_id=destino.responsavel_id,
        data_limite=prazo,
    )
    db.session.add(nova)
    db.session.flush()
    nova.funcionarios = equipe_voltando  # quem fez a fase anterior, aprovações zeradas
    o.fase_atual_id = fase_destino.id_fase
    if destino.responsavel_id:
        o.responsavel_id = destino.responsavel_id

    db.session.add(Comentario(
        projeto_id=o.projeto_id,
        objeto_id=o.id,
        usuario_id=u.id,
        texto=f"↩️ Devolvido de «{fase_origem.nome_fase}» para «{fase_destino.nome_fase}»: {motivo}",
    ))
    renumerar_prioridades(*equipe_saindo, *[f.id_func for f in equipe_voltando])
    db.session.commit()

    notificar_devolucao(o, fase_origem, fase_destino, motivo, u.nome, equipe_voltando)
    return jsonify(o.to_dict())


@app.route("/api/objetos/<int:oid>/reabrir", methods=["POST"])
@requer_perfil_api("admin", "gestor")
def api_reabrir_modulo(oid):
    """Desfaz a conclusão: reabre a última fase com a mesma equipe (aprovações zeradas)."""
    o = Objeto.query.get_or_404(oid)
    if not o.concluido_em:
        return jsonify({"erro": "Este módulo não está concluído."}), 400
    ultima = o.historico_fases.first()  # ordenado por data_entrada desc
    nova = ObjetoFase(
        objeto_id=o.id,
        id_fase=ultima.id_fase if ultima else o.fase_atual_id,
        responsavel_fase_id=ultima.responsavel_fase_id if ultima else o.responsavel_id,
        data_limite=ultima.data_limite if ultima else o.data_limite,
    )
    db.session.add(nova)
    db.session.flush()
    equipe = list(ultima.funcionarios) if ultima else []
    nova.funcionarios = equipe
    o.fase_atual_id = nova.id_fase
    o.concluido_em = None
    renumerar_prioridades(*[f.id_func for f in equipe])
    db.session.commit()
    return jsonify(o.to_dict())


# ═══════════════════════════════════════════════════════════════════════════════
#  API: Reatribuir funcionário na fase ativa de um objeto
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/api/objetos/<int:oid>/reatribuir-fase", methods=["PUT"])
@requer_perfil_api("admin", "gestor")
def api_reatribuir_fase(oid):
    """Reatribui o responsável e/ou equipe na fase ativa de um objeto (módulo)."""
    o = Objeto.query.get_or_404(oid)
    body = request.get_json()

    # Buscar a fase ativa (data_saida = NULL)
    fase_ativa = ObjetoFase.query.filter_by(objeto_id=oid, data_saida=None).first()
    if not fase_ativa:
        return jsonify({"erro": "Este módulo não possui uma fase ativa no momento."}), 400

    fase = db.session.get(Fase, fase_ativa.id_fase)

    # Reatribuir responsável principal da fase
    novo_resp_id = body.get("novo_responsavel_id")
    if novo_resp_id:
        novo_resp = Funcionario.query.get_or_404(novo_resp_id)
        # Validar elegibilidade
        if fase and fase.funcoes_exigidas:
            funcoes_func = {f.id_funcao for f in novo_resp.funcoes}
            funcoes_fase = {f.id_funcao for f in fase.funcoes_exigidas}
            if not funcoes_func.intersection(funcoes_fase):
                nomes_exigidas = ", ".join([f.nome_funcao for f in fase.funcoes_exigidas])
                return jsonify({
                    "erro": f"O funcionário '{novo_resp.nome}' não possui as funções exigidas por esta fase. Funções necessárias: {nomes_exigidas}"
                }), 400
        if fase_ativa.responsavel_fase_id != novo_resp.id_func:
            notificar_atribuicao(novo_resp, o.projeto, fase, o)
        fase_ativa.responsavel_fase_id = novo_resp_id
        o.responsavel_id = novo_resp_id

    # Substituir toda a equipe da fase ativa
    funcionarios_ids = body.get("funcionarios_ids")
    if funcionarios_ids is not None:
        novos_funcs = []
        for fid in funcionarios_ids:
            func = Funcionario.query.get(fid)
            if not func:
                continue
            # Validar elegibilidade
            if fase and fase.funcoes_exigidas:
                funcoes_func = {f.id_funcao for f in func.funcoes}
                funcoes_fase = {f.id_funcao for f in fase.funcoes_exigidas}
                if not funcoes_func.intersection(funcoes_fase):
                    nomes_exigidas = ", ".join([fn.nome_funcao for fn in fase.funcoes_exigidas])
                    return jsonify({
                        "erro": f"O funcionário '{func.nome}' não possui as funções exigidas. Funções necessárias: {nomes_exigidas}"
                    }), 400
            novos_funcs.append(func)
        antigos = list(fase_ativa.funcionarios)
        afetados = {f.id_func for f in antigos} | {f.id_func for f in novos_funcs}
        for f in novos_funcs:
            if f not in antigos:
                notificar_atribuicao(f, o.projeto, fase, o)
        for f in antigos:
            if f not in novos_funcs:
                notificar_remocao(f, o.projeto, fase, o)
        fase_ativa.funcionarios = novos_funcs
        renumerar_prioridades(*afetados)

    db.session.commit()
    return jsonify(o.to_dict(include_historico=True))


# ═══════════════════════════════════════════════════════════════════════════════
#  API: Prioridades (fila numérica por funcionário)
# ═══════════════════════════════════════════════════════════════════════════════

def _funcionarios_com_trabalho_atual(objeto_ids):
    """IDs dos funcionários na fase ativa dos objetos informados (antes de excluí-los)."""
    if not objeto_ids:
        return set()
    rows = db.session.execute(
        db.select(objeto_fase_funcionario.c.id_funcionario)
        .join(ObjetoFase, ObjetoFase.id == objeto_fase_funcionario.c.id_objeto_fase)
        .where(ObjetoFase.objeto_id.in_(objeto_ids), ObjetoFase.data_saida.is_(None))
    ).fetchall()
    return {r[0] for r in rows}


def _item_fila(of, prioridade):
    o = of.objeto
    dias_restantes = of.dias_restantes_sla()
    return {
        "objeto_fase_id": of.id,
        "objeto_id": o.id,
        "prioridade": prioridade,
        "os": o.projeto.os if o.projeto else "",
        "projeto_nome": o.projeto.nome if o.projeto else "",
        "cliente": o.projeto.cliente if o.projeto else "",
        "modulo": o.nome,
        "fase_nome": of.fase.nome_fase if of.fase else "",
        "fase_cor": of.fase.cor if of.fase else "#94a3b8",
        "data_limite_fase": of.data_limite.isoformat() if of.data_limite else None,
        "dias_restantes_fase": dias_restantes,
        "data_limite_modulo": o.data_limite.isoformat() if o.data_limite else None,
        "dias_restantes_modulo": o.dias_restantes_sla(),
        "dias_na_fase": of.dias_na_fase(),
    }


def _fila_dict(func):
    ids = fila_funcionario(func.id_func)
    fases = {of.id: of for of in ObjetoFase.query.filter(ObjetoFase.id.in_(ids)).all()} if ids else {}
    return {
        "funcionario": {
            "id": func.id_func,
            "nome": func.nome,
            "funcoes": [f.nome_funcao for f in func.funcoes],
        },
        "itens": [_item_fila(fases[of_id], pos) for pos, of_id in enumerate(ids, start=1)],
    }


@app.route("/api/prioridades", methods=["GET"])
@requer_perfil_api("admin", "gestor")
def api_listar_prioridades():
    """Fila de trabalhos atuais de todos os funcionários."""
    versao = versao_atual()
    funcs = Funcionario.query.order_by(Funcionario.nome).all()
    resposta = jsonify([_fila_dict(f) for f in funcs])
    resposta.headers["X-Versao"] = str(versao)
    return resposta


@app.route("/api/prioridades/<int:fid>", methods=["GET"])
@requer_perfil_api("admin", "gestor")
def api_prioridades_funcionario(fid):
    return jsonify(_fila_dict(Funcionario.query.get_or_404(fid)))


@app.route("/api/prioridades/<int:fid>", methods=["PUT"])
@requer_perfil_api("admin")
def api_definir_prioridades(fid):
    """Reordena a fila inteira. Body: {"ordem": [objeto_fase_id, ...]} (1º = prioridade 1)."""
    func = Funcionario.query.get_or_404(fid)
    body = request.get_json() or {}
    ordem_antes = fila_funcionario(fid)
    try:
        definir_ordem(fid, body.get("ordem") or [])
    except FilaDesatualizada as e:
        db.session.rollback()
        return jsonify({"erro": str(e), "fila": _fila_dict(func)}), 409
    db.session.commit()
    return jsonify(_notificar_fila_alterada(func, ordem_antes))


@app.route("/api/prioridades/<int:fid>/mover", methods=["POST"])
@requer_perfil_api("admin")
def api_mover_prioridade(fid):
    """Move um trabalho para uma posição. Body: {"objeto_fase_id": int, "posicao": int}."""
    func = Funcionario.query.get_or_404(fid)
    body = request.get_json() or {}
    try:
        of_id = int(body.get("objeto_fase_id"))
        posicao = int(body.get("posicao"))
    except (TypeError, ValueError):
        return jsonify({"erro": "objeto_fase_id e posicao são obrigatórios"}), 400
    ordem_antes = fila_funcionario(fid)
    try:
        mover_para_posicao(fid, of_id, posicao)
    except FilaDesatualizada as e:
        db.session.rollback()
        return jsonify({"erro": str(e), "fila": _fila_dict(func)}), 409
    db.session.commit()
    return jsonify(_notificar_fila_alterada(func, ordem_antes))


def _notificar_fila_alterada(func, ordem_antes):
    """Envia a nova fila ao funcionário se a ordem mudou; devolve o dict da fila."""
    fila = _fila_dict(func)
    ordem_depois = [i["objeto_fase_id"] for i in fila["itens"]]
    if ordem_depois != ordem_antes:
        pos_antes = {of_id: i for i, of_id in enumerate(ordem_antes)}
        mudaram = {of_id for i, of_id in enumerate(ordem_depois) if pos_antes.get(of_id) != i}
        notificar_prioridade(func, fila["itens"], destacar_ids=mudaram)
    return fila


# ═══════════════════════════════════════════════════════════════════════════════
#  API: Kanban board data
# ═══════════════════════════════════════════════════════════════════════════════

def calcular_relacao_funcionario(objeto, func_id):
    """Calcula as relações de um funcionário com um card/objeto.
    
    Retorna lista de strings: 'pendente', 'concluido', 'futuro'
    """
    relacoes = set()
    
    # 1. Verificar se está na fase ativa
    fase_ativa = ObjetoFase.query.filter_by(objeto_id=objeto.id, data_saida=None).first()
    if fase_ativa:
        func_ids_fase = [f.id_func for f in fase_ativa.funcionarios]
        if func_id in func_ids_fase:
            if fase_ativa.funcionario_ja_aprovou(func_id):
                relacoes.add("concluido")
            else:
                relacoes.add("pendente")
    
    # 2. Verificar fases passadas (concluído)
    fases_passadas = ObjetoFase.query.filter(
        ObjetoFase.objeto_id == objeto.id,
        ObjetoFase.data_saida.isnot(None)
    ).all()
    for fp in fases_passadas:
        if func_id in [f.id_func for f in fp.funcionarios]:
            relacoes.add("concluido")
            break
    
    # 3. Verificar etapas futuras no roadmap
    etapas = parse_etapas(objeto.etapas_pre_definidas)
    if etapas:
        idx = objeto.calcular_indice_fase_atual()
        etapas_futuras = etapas[idx + 1:] if idx != -1 else etapas
        for e in etapas_futuras:
            if e.get("funcionario_id") == func_id:
                relacoes.add("futuro")
                break
    
    return list(relacoes) if relacoes else []


def ids_objetos_relacionados(func_id):
    """IDs dos objetos com que o funcionário tem relação: atribuído em qualquer fase
    (atual ou passada) ou pré-definido em alguma etapa do roadmap."""
    # Query 1: Cards onde o funcionário está atribuído em qualquer fase
    assigned_ids = db.session.query(Objeto.id).join(ObjetoFase).join(
        objeto_fase_funcionario,
        objeto_fase_funcionario.c.id_objeto_fase == ObjetoFase.id,
    ).filter(
        objeto_fase_funcionario.c.id_funcionario == func_id
    ).distinct().all()
    assigned_ids = {r[0] for r in assigned_ids}

    # Query 2: Cards onde o funcionário está no roadmap
    roadmap_candidates = Objeto.query.filter(
        Objeto.etapas_pre_definidas.isnot(None),
        Objeto.etapas_pre_definidas != ''
    ).all()
    roadmap_ids = set()
    for o in roadmap_candidates:
        etapas = parse_etapas(o.etapas_pre_definidas)
        for e in etapas:
            if e.get("funcionario_id") == func_id:
                roadmap_ids.add(o.id)
                break

    return assigned_ids | roadmap_ids


@app.route("/api/kanban", methods=["GET"])
@requer_perfil_api("admin", "gestor", "funcionario")
def api_kanban():
    """Retorna dados do board Kanban: fases como colunas + objetos.

    - Funcionário: vê apenas os cards com que tem relação.
    - Admin/Gestor: vê todos os cards. Com ?funcionario_id=X, vê apenas os cards
      relacionados ao funcionário X (atuais, concluídos e futuros), com a relação
      calculada para X.
    """
    # Lida antes dos dados: se algo mudar durante a montagem, a próxima consulta percebe
    versao = versao_atual()
    u = get_usuario_logado()
    fases = Fase.query.filter(db.or_(Fase.ativa == True, Fase.ativa == None)).order_by(Fase.ordem).all()

    # Funcionário cujos cards devem ser filtrados (None = sem filtro)
    filtro_func_id = None
    # Funcionário usado para calcular a relação de cada card
    relacao_func_id = None
    if u.perfil_efetivo == "funcionario":
        if not u.funcionario:
            # Usuário sem funcionário vinculado não tem cards
            filtro_func_id = -1
        else:
            filtro_func_id = relacao_func_id = u.funcionario.id_func
    else:
        fid = request.args.get("funcionario_id")
        if fid:
            try:
                fid = int(fid)
            except (ValueError, TypeError):
                return jsonify({"erro": "funcionario_id inválido"}), 400
            if not db.session.get(Funcionario, fid):
                return jsonify({"erro": "Funcionário não encontrado"}), 404
            filtro_func_id = relacao_func_id = fid
        else:
            # Compatibilidade: relação sem filtrar os cards
            rfid = request.args.get("relacao_func_id")
            if rfid:
                try:
                    relacao_func_id = int(rfid)
                except (ValueError, TypeError):
                    pass

    objetos_query = Objeto.query
    if filtro_func_id is not None:
        all_ids = ids_objetos_relacionados(filtro_func_id) if filtro_func_id > 0 else set()
        if all_ids:
            objetos_query = Objeto.query.filter(Objeto.id.in_(all_ids))
        else:
            objetos_query = Objeto.query.filter(db.literal(False))

    # Módulos concluídos só aparecem quando pedidos (?concluidos=1)
    incluir_concluidos = request.args.get("concluidos") == "1"
    if not incluir_concluidos:
        objetos_query = objetos_query.filter(Objeto.concluido_em.is_(None))
    objetos = objetos_query.all()

    # Montar board
    board = {}
    for fase in fases:
        board[fase.id_fase] = {
            **fase.to_dict(include_funcoes=False),
            "projetos": [],
            "objetos": [],
        }
    board["sem_fase"] = {"id": None, "nome": "Sem Fase", "cor": "#94a3b8", "ordem": -1, "projetos": [], "objetos": []}
    if incluir_concluidos:
        board["concluidos"] = {"id": "concluidos", "nome": "✅ Concluídos", "cor": "#22c55e", "ordem": 10**6,
                               "projetos": [], "objetos": []}

    for o in objetos:
        if o.concluido_em:
            key = "concluidos"
        else:
            key = o.fase_atual_id if o.fase_atual_id and o.fase_atual_id in board else "sem_fase"
        obj_dict = o.to_dict()
        
        # Adicionar relação do funcionário se solicitado
        if relacao_func_id:
            obj_dict["relacao_funcionario"] = calcular_relacao_funcionario(o, relacao_func_id)
            # Etapa pré-definida já passada e executada por outra pessoa: sem relação real
            if filtro_func_id and not obj_dict["relacao_funcionario"]:
                continue
        else:
            obj_dict["relacao_funcionario"] = None
        
        board[key]["objetos"].append(obj_dict)
        board[key]["projetos"].append(obj_dict)
        
    resposta = jsonify(list(board.values()))
    resposta.headers["X-Versao"] = str(versao)
    return resposta


# ═══════════════════════════════════════════════════════════════════════════════
#  API: Funcionários elegíveis para uma fase
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/api/fases/<int:fid>/funcionarios-elegiveis", methods=["GET"])
@requer_perfil_api("admin", "gestor")
def api_funcionarios_elegiveis(fid):
    fase = Fase.query.get_or_404(fid)
    if not fase.funcoes_exigidas:
        funcionarios = Funcionario.query.all()
    else:
        funcao_ids = [f.id_funcao for f in fase.funcoes_exigidas]
        funcionarios = Funcionario.query.join(
            funcionario_funcao
        ).filter(
            funcionario_funcao.c.id_funcao.in_(funcao_ids)
        ).distinct().all()
    return jsonify([f.to_dict() for f in funcionarios])


# ═══════════════════════════════════════════════════════════════════════════════
#  API: Comentários
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/api/objetos/<int:oid>/comentarios", methods=["GET"])
@requer_perfil_api("admin", "gestor", "funcionario")
def api_listar_comentarios_objeto(oid):
    Objeto.query.get_or_404(oid)
    comentarios = Comentario.query.filter_by(objeto_id=oid).order_by(
        Comentario.criado_em.desc()
    ).all()
    return jsonify([c.to_dict() for c in comentarios])

@app.route("/api/objetos/<int:oid>/comentarios", methods=["POST"])
@requer_perfil_api("admin", "gestor", "funcionario")
def api_criar_comentario_objeto(oid):
    obj = Objeto.query.get_or_404(oid)
    u = get_usuario_logado()
    body = request.get_json()
    texto = body.get("texto", "").strip()
    if not texto:
        return jsonify({"erro": "Texto é obrigatório"}), 400
    comentario = Comentario(
        projeto_id=obj.projeto_id,
        objeto_id=oid,
        usuario_id=u.id,
        texto=texto,
    )
    db.session.add(comentario)
    db.session.commit()

    # Avisa a equipe da fase atual e o responsável pelo módulo (o autor não recebe)
    fase_ativa = ObjetoFase.query.filter_by(objeto_id=oid, data_saida=None).first()
    destinatarios = [f.email for f in (fase_ativa.funcionarios if fase_ativa else [])]
    if obj.responsavel:
        destinatarios.append(obj.responsavel.email)
    notificar_comentario(obj, comentario, destinatarios)
    return jsonify(comentario.to_dict()), 201

@app.route("/api/projetos/<int:pid>/comentarios", methods=["GET"])
@requer_perfil_api("admin", "gestor", "funcionario")
def api_listar_comentarios_projeto(pid):
    Projeto.query.get_or_404(pid)
    comentarios = Comentario.query.filter_by(projeto_id=pid).order_by(
        Comentario.criado_em.desc()
    ).all()
    return jsonify([c.to_dict() for c in comentarios])

@app.route("/api/projetos/<int:pid>/comentarios", methods=["POST"])
@requer_perfil_api("admin", "gestor", "funcionario")
def api_criar_comentario_projeto(pid):
    Projeto.query.get_or_404(pid)
    u = get_usuario_logado()
    body = request.get_json()
    texto = body.get("texto", "").strip()
    if not texto:
        return jsonify({"erro": "Texto é obrigatório"}), 400
    comentario = Comentario(
        projeto_id=pid,
        usuario_id=u.id,
        texto=texto,
    )
    db.session.add(comentario)
    db.session.commit()
    return jsonify(comentario.to_dict()), 201


@app.route("/api/comentarios/<int:cid>", methods=["DELETE"])
@requer_perfil_api("admin")
def api_deletar_comentario(cid):
    c = Comentario.query.get_or_404(cid)
    db.session.delete(c)
    db.session.commit()
    return jsonify({"ok": True})


# ═══════════════════════════════════════════════════════════════════════════════
#  API: Histórico Atividade
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/api/historico/<os_code>", methods=["GET"])
@requer_perfil_api("admin", "gestor", "funcionario")
def api_historico_atividade(os_code):
    p = Projeto.query.filter_by(os=os_code).first()
    if not p:
        return jsonify({"erro": "OS não encontrada"}), 404
        
    resultado = {
        "os": p.os,
        "cliente": p.cliente or "",
        "descricao": p.descricao or "",
        "modulos": []
    }
    
    for obj in p.objetos:
        eventos = []
        # Histórico de Fases
        for of in obj.historico_fases:
            eventos.append({
                "tipo": "fase",
                "data": of.data_entrada,
                "data_str": of.data_entrada.strftime("%d/%m/%Y %H:%M"),
                "fase_nome": of.fase.nome_fase if of.fase else "Desconhecida",
                "fase_cor": of.fase.cor if of.fase else "#94a3b8",
                "responsavel": of.responsavel_fase.nome if of.responsavel_fase else "Não Atribuído",
                "tmo_dias": of.dias_na_fase()
            })
            
        # Comentários
        for c in Comentario.query.filter_by(objeto_id=obj.id).all():
            eventos.append({
                "tipo": "comentario",
                "data": c.criado_em,
                "data_str": c.criado_em.strftime("%d/%m/%Y %H:%M"),
                "autor": c.usuario.nome if c.usuario else "Desconhecido",
                "texto": c.texto
            })
            
        if obj.concluido_em:
            eventos.append({
                "tipo": "conclusao",
                "data": obj.concluido_em,
                "data_str": obj.concluido_em.strftime("%d/%m/%Y %H:%M"),
            })

        # Ordenar do mais antigo para o mais novo
        eventos.sort(key=lambda x: x["data"])
        
        # Formatar a data original para string ISO
        for e in eventos:
            e["data_iso"] = e["data"].isoformat()
            del e["data"]
            
        # Adicionar fases futuras esperadas (se houver fluxo pré-definido)
        etapas_list = parse_etapas(obj.etapas_pre_definidas)
        if etapas_list:
            fases_futuras_etapas = []
            idx = obj.calcular_indice_fase_atual()
            if idx != -1:
                fases_futuras_etapas = etapas_list[idx+1:]
            else:
                fases_futuras_etapas = etapas_list
                
            for etapa in fases_futuras_etapas:
                f = Fase.query.get(etapa["fase_id"])
                if f:
                    func_nome = "—"
                    if etapa.get("funcionario_id"):
                        func = Funcionario.query.get(etapa["funcionario_id"])
                        func_nome = func.nome if func else "—"
                    
                    data_esperada = "Pendente"
                    if etapa.get("data_limite"):
                        try:
                            dt = date.fromisoformat(etapa["data_limite"])
                            data_esperada = dt.strftime("%d/%m/%Y")
                        except (ValueError, TypeError):
                            pass
                    inicio_esperado = None
                    if etapa.get("data_inicio"):
                        try:
                            inicio_esperado = date.fromisoformat(etapa["data_inicio"]).strftime("%d/%m/%Y")
                        except (ValueError, TypeError):
                            pass
                    
                    eventos.append({
                        "tipo": "fase_futura",
                        "data_str": data_esperada,
                        "inicio_str": inicio_esperado,
                        "fase_nome": f.nome_fase,
                        "fase_cor": f.cor,
                        "responsavel": func_nome,
                        "tmo_dias": 0,
                        "data_iso": None
                    })
            
        resultado["modulos"].append({
            "id": obj.id,
            "nome": obj.nome,
            "eventos": eventos
        })
        
    return jsonify(resultado)

# ═══════════════════════════════════════════════════════════════════════════════
#  SEED: Criar admin padrão se não existir
# ═══════════════════════════════════════════════════════════════════════════════

def seed_admin():
    """Cria o admin padrão se nenhum admin existir."""
    if Usuario.query.filter_by(perfil="admin").count() == 0:
        admin = Usuario(
            nome="Administrador",
            email="admin@mind.com.br",
            hash_senha=bcrypt.generate_password_hash("admin123").decode("utf-8"),
            perfil="admin",
            trocar_senha=False,
        )
        db.session.add(admin)
        db.session.commit()
        print("[SEED] Usuário admin criado: admin@mind.com.br / admin123")


def seed_dados_reais():
    """Popula funções, funcionários, fases e usuários da Mind."""
    from seed_data import seed
    seed(bcrypt)


with app.app_context():
    seed_dados_reais()
    seed_admin()
    if vincular_usuarios_funcionarios() + sincronizar_contas_com_funcionarios():
        db.session.commit()
    if not db.session.get(EstadoSistema, 1):
        try:
            db.session.add(EstadoSistema(id=1, versao=0))
            db.session.commit()
        except Exception:  # outro processo criou a linha ao mesmo tempo
            db.session.rollback()
    # Fecha as conexões abertas na inicialização. O uWSGI (PythonAnywhere) cria os
    # workers copiando este processo; uma conexão MySQL herdada por vários workers
    # corrompe o canal SSL ("MySQL server has gone away / SSLEOFError").
    db.session.remove()
    db.engine.dispose()


# ═══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    app.run(debug=True, port=5000, use_reloader=False)

@app.cli.command("testar-email")
@click.argument("destino")
def testar_email_command(destino):
    """Envia um e-mail de teste para DESTINO e mostra a configuração usada."""
    from notifications import enviar_teste
    cfg = app.config
    print(f"EMAIL_ATIVO={cfg.get('EMAIL_ATIVO')} | provedor={cfg.get('EMAIL_PROVEDOR')} | "
          f"remetente={cfg.get('EMAIL_REMETENTE')}")
    if cfg.get("EMAIL_REDIRECIONAR_PARA"):
        print(f"MODO DE TESTE: todos os e-mails vão para {cfg['EMAIL_REDIRECIONAR_PARA']}")
    if cfg.get("EMAIL_PROVEDOR") == "smtp":
        print(f"SMTP {cfg.get('SMTP_HOST')}:{cfg.get('SMTP_PORT')} usuário={cfg.get('SMTP_USER')} "
              f"senha={'definida' if cfg.get('SMTP_PASS') else 'VAZIA'}")
    try:
        enviar_teste(destino)
        print(f"OK: e-mail de teste enviado para {destino}. Confira a caixa de entrada (e o spam).")
    except Exception as e:  # noqa: BLE001 — mostrar qualquer erro do provedor
        print(f"FALHOU: {e}")


@app.cli.command("processar-emails")
def processar_emails_command():
    """Envia os e-mails pendentes da fila (para tarefa agendada no PythonAnywhere)."""
    enviados, falhas = processar_fila(limite=200)
    print(f"E-mails enviados: {enviados} | falhas: {falhas}")


@app.cli.command("verificar-sla")
def verificar_sla_command():
    """Verifica SLAs vencidos e envia os avisos (para tarefa agendada diária)."""
    verificar_sla_projetos()
    enviados, falhas = processar_fila(limite=200)
    print(f"SLA verificado. E-mails enviados: {enviados} | falhas: {falhas}")


@app.cli.command("migrate-prod")
def migrate_prod_command():
    """Migra dados da tabela projetos para objetos em produção (MySQL)."""
    from sqlalchemy import text
    print("Iniciando migração de projetos para objetos...")
    
    projetos = Projeto.query.all()
    if not projetos:
        print("Nenhum projeto encontrado. Nada a migrar.")
        return

    migrados = 0
    for p in projetos:
        obj = Objeto.query.filter_by(projeto_id=p.projeto_id).first()
        if obj:
            continue

        nome_objeto = p.nome or "Objeto Único"
        fase_atual_id = None
        
        try:
            # Tenta ler colunas antigas via SQL puro
            result = db.session.execute(text("SELECT atividade, fase_atual_id FROM projetos WHERE projeto_id = :pid"), {"pid": p.projeto_id}).fetchone()
            if result:
                if result[0]:
                    nome_objeto = result[0]
                if result[1]:
                    fase_atual_id = result[1]
        except Exception:
            db.session.rollback()
            
        novo_obj = Objeto(
            projeto_id=p.projeto_id,
            nome=nome_objeto[:200],
            descricao=p.descricao,
            data_limite=p.data_limite,
            responsavel_id=p.responsavel_id,
            fase_atual_id=fase_atual_id
        )
        db.session.add(novo_obj)
        migrados += 1
        
    # Copia comentários
    try:
        db.session.execute(text("UPDATE comentarios SET objeto_id = projeto_id WHERE objeto_id IS NULL AND projeto_id IS NOT NULL"))
    except Exception:
        db.session.rollback()
        
    try:
        db.session.commit()
        print(f"Migração concluída! {migrados} objetos criados.")
    except Exception as e:
        db.session.rollback()
        print(f"Erro ao salvar: {e}")
