"""Aplicação web: formulário -> Termo de Responsabilidade em PDF.

Rodar:  python app.py   (abre em http://localhost:5000)
"""

import json
import os
import re
import shutil
import tempfile
import threading
import unicodedata
from datetime import date, datetime, timedelta

import hashlib
import hmac
import secrets
from urllib.parse import urlsplit

from flask import (Flask, abort, g, jsonify, redirect, render_template, request, send_from_directory, session,
                   url_for)

import acesso
import assistente
import auditoria
import cep
import comparativo
import configuracao
import d4sign
import diretorio
import estoque
import gerador
import inventario
import liberacao
import limites
import segredos

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SAIDA = os.path.join(BASE_DIR, "saida")


ENV_ESSENCIAIS = ("GRAPH_TENANT_ID", "GRAPH_CLIENT_ID", "GRAPH_CLIENT_SECRET", "EMAIL_REMETENTE", "GROQ_API_KEY")


def _carregar_env():
    """Lê o arquivo .env (CHAVE=valor) sem dependências externas. Variável já definida no sistema vence.

    Os valores sensíveis (segredos.SENSIVEIS) entram como estão e são resolvidos depois, em
    segredos.carregar_segredos_ambiente(): texto puro, dpapi:... (só Windows) ou NOME_FILE (Linux/Docker).
    Devolve a lista de erros (só nomes de variáveis).
    """
    erros = []
    caminho = os.path.join(BASE_DIR, ".env")
    if not os.path.exists(caminho):
        # normal no Docker: o .env do servidor chega como variáveis de ambiente (env_file), não como arquivo
        print(f"[CONFIG] Arquivo .env não encontrado em {caminho}; usando só as variáveis de ambiente", flush=True)
        return erros
    # utf-8-sig: o Bloco de Notas pode salvar com BOM, que grudaria no nome da primeira chave
    with open(caminho, encoding="utf-8-sig") as f:
        for linha in f:
            linha = linha.strip()
            if linha and not linha.startswith("#") and "=" in linha:
                k, v = linha.split("=", 1)
                k, v = k.strip(), v.strip().strip('"').strip("'")
                if k not in segredos.SENSIVEIS:
                    try:
                        v = segredos.abrir_valor(v, k)  # dpapi:... = chave criptografada
                    except segredos.ErroDpapiForaDoWindows as e:
                        erros.append(str(e))
                        v = ""
                    except Exception:
                        print(f"[CONFIG] {k} está criptografada para outro usuário/computador: "
                              "digite a chave de novo no .env e rode 'python segredos.py proteger'", flush=True)
                        v = ""
                os.environ.setdefault(k, v)
    print(f"[CONFIG] .env carregado de {caminho}", flush=True)
    return erros


def _parar_na_subida(erros):
    print("[CONFIG] ERRO: o sistema não vai subir até corrigir:", flush=True)
    for e in erros:
        print("  - " + e.replace("\n", "\n    "), flush=True)
    raise SystemExit(1)


def _avisar_env_faltando():
    faltando = [k for k in ENV_ESSENCIAIS if not os.environ.get(k, "").strip()]
    if faltando:
        print(f"[CONFIG] ATENÇÃO: sem valor no .env: {', '.join(faltando)}", flush=True)


_erros_config = _carregar_env()
_e, _avisos_config = segredos.carregar_segredos_ambiente()  # NOME_FILE, dpapi: e registro para mascarar
_erros_config += _e
segredos.instalar()  # daqui em diante nenhum valor sensível do .env sai em log ou console
_e, _a = configuracao.verificar_subida(BASE_DIR, segredos.SENSIVEIS)
_erros_config += _e
for _aviso in _avisos_config + _a:
    print("[CONFIG] AVISO: " + _aviso, flush=True)
if _erros_config:
    _parar_na_subida(_erros_config)
print(f"[CONFIG] Modo {'PRODUÇÃO' if configuracao.modo_producao() else 'desenvolvimento'}", flush=True)
_avisar_env_faltando()
os.umask(0o077)  # termos, registros e senhas legíveis só pelo usuário que roda o app (no Linux)
os.makedirs(SAIDA, exist_ok=True)
app = Flask(__name__)
try:
    app.secret_key = acesso.chave_sessao()
except configuracao.ErroConfiguracao as _erro:
    _parar_na_subida([str(_erro)])
segredos.registrar(app.secret_key)
app.config.update(
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",  # o navegador não manda o cookie em POST vindo de outro site
    # Secure: produção é só HTTPS (padrão true; false em produção nem sobe, veja configuracao.py).
    # Fora de produção, true só quando o site for acessado exclusivamente por HTTPS.
    SESSION_COOKIE_SECURE=configuracao.cookie_seguro(),
)

# Rotas abertas: login, estáticos e o webhook (chamado pela D4Sign, protegido pelo segredo na URL)
ROTAS_PUBLICAS = {"static", "webhook_d4sign", "login", "login_codigo", "login_reenviar", "senha_esqueci",
                  "senha_nova", "senha_reenviar", "senha_link"}


@app.before_request
def conferir_origem():
    """POST só vindo deste site. O SameSite=Lax não barra outro *.empresa.com.br (é o mesmo "site").

    Sem Origin E sem Referer também é recusado: todo navegador atual manda Origin em POST (formulário ou
    fetch), e a política Referrer-Policy: same-origin mantém o Referer. Exceção: o webhook da D4Sign.
    """
    if request.method in ("GET", "HEAD", "OPTIONS") or request.endpoint == "webhook_d4sign":
        return None
    origem = request.headers.get("Origin") or request.headers.get("Referer")
    if not origem or urlsplit(origem).netloc != request.host:
        app.logger.warning("POST recusado: origem %s para %s", origem or "(ausente)", request.path)
        _auditar_seguro("origem_recusada", resultado="negado", por=session.get("usuario") or "anônimo",
                        origem=(origem or "(sem Origin e sem Referer)")[:200])
        abort(403)
    return None


@app.before_request
def exigir_login():
    """Todo o site exige login (o termo tem CPF e RG). Veja acesso.py."""
    email = session.get("usuario")
    if email and acesso.sessao_valida(email, session.get("versao")):
        g.usuario = {"email": email, "nome": acesso.nome(email), "admin": acesso.e_admin(email),
                     "ve_termos": acesso.pode_ver_termos(email), "le_auditoria": _pode_ler_auditoria(email)}
        return None
    g.usuario = None
    if email:  # tinha sessão, mas a senha mudou ou o acesso foi retirado (registra uma vez só)
        session.pop("usuario", None)
        _auditar_seguro("sessao_encerrada", resultado="negado", por=email, por_nome=acesso.nome(email))
    if request.endpoint in ROTAS_PUBLICAS:
        return None
    session.pop("usuario", None)
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "erro": "Sua sessão expirou. Recarregue a página e entre de novo."}), 401
    return redirect(url_for("login", proximo=request.full_path if request.query_string else request.path))


@app.before_request
def limitar_por_ip():
    """Limite por IP (limites.py) no login, senha e assistente. Responde 429 com Retry-After.
    Telas de login/senha não contam para quem já está logado (elas só redirecionam)."""
    grupo = limites.grupo_da_rota(request.endpoint, request.method)
    if not grupo or (g.usuario and grupo != "assistente"):
        return None
    espera = limites.registrar(grupo, _ip_cliente())
    if not espera:
        return None
    app.logger.warning("Limite por IP (%s) atingido por %s em %s", grupo, _ip_cliente(), request.endpoint)
    if limites.primeira_recusa(grupo, _ip_cliente()):  # uma linha por IP e janela, não uma por tentativa
        _auditar_seguro("limite_excedido", resultado="negado", por=session.get("usuario") or "anônimo",
                        grupo=grupo, espera_s=espera)
    minutos = (espera + 59) // 60
    msg = f"Muitas tentativas deste computador. Aguarde {minutos} min e tente de novo."
    if request.path.startswith("/api/"):
        resp = jsonify({"ok": False, "erro": msg})
    else:
        resp = app.response_class(msg, mimetype="text/plain")
    resp.status_code = 429
    resp.headers["Retry-After"] = str(espera)
    return resp


# ---------------------------------------------------------------- auditoria geral (veja auditoria.py)
# Rotas com segredo no caminho: nunca vão para a auditoria nem para o log como foram chamadas
ROTAS_COM_SEGREDO = {"webhook_d4sign": "/webhook/d4sign/[segredo]", "senha_link": "/senha/definir/[link]"}


def _contexto_auditoria():
    endpoint = request.endpoint or ""
    if endpoint in ROTAS_COM_SEGREDO:
        return {"metodo": request.method, "rota": ROTAS_COM_SEGREDO[endpoint], "endpoint": endpoint,
                "parametros": {}, "sessao": session.get("sid", "")}
    return {"metodo": request.method, "rota": request.path[:200], "endpoint": endpoint,
            "parametros": dict(request.view_args or {}), "sessao": session.get("sid", "")}


def _ip_cliente():
    """IP de quem fez a requisição. Atrás do Caddy, o Waitress já trocou o remote_addr pelo IP real (só quando a
    conexão vem do proxy confiável, TRUSTED_PROXY); o X-Forwarded-For cru nunca é usado, porque qualquer um o envia."""
    return request.remote_addr or ""


def _auditar(acao, resultado="sucesso", alvo="", por=None, por_nome=None, **detalhes):
    """Grava na auditoria em nome de quem está logado (ou de `por`, nas telas de login).
    Erro de gravação sobe: quem chama decide se a ação continua sem log (exclusões não continuam)."""
    usuario = g.get("usuario") or {}
    g.auditado = True  # o registro automático (após a resposta) não duplica esta ação
    # ip_encaminhado fica vazio: o X-Forwarded-For já foi validado e aplicado pelo Waitress em _ip_cliente()
    return auditoria.registrar(acao, por or usuario.get("email", ""), por_nome or usuario.get("nome") or acesso.nome(por or ""),
                               _ip_cliente(), "",
                               request.headers.get("User-Agent", "")[:300], detalhes, resultado=resultado, alvo=alvo,
                               contexto=_contexto_auditoria())


def _auditar_seguro(acao, **kw):
    """Para eventos em que a falha do log não deve derrubar a tela (login, consultas)."""
    try:
        return _auditar(acao, **kw)
    except Exception:
        app.logger.exception("Falha ao gravar a auditoria (%s)", acao)
        return None


# Ações registradas automaticamente depois da resposta: endpoint -> ação (veja auditoria.ACOES).
# Rotas que já registram com mais detalhe chamam _auditar() e ficam de fora sozinhas.
AUDITORIA_POR_ROTA = {
    "inventario_cadastrar_modelo": "modelo_cadastrado", "inventario_remover_modelo": "modelo_removido",
    "inventario_incluir": "item_incluido", "inventario_editar": "item_editado", "inventario_trocar": "item_trocado",
    "inventario_baixar": "item_baixado", "inventario_bonus": "bonus_registrado",
    "inventario_cancelar_bonus": "bonus_cancelado", "inventario_pilhas": "pilhas_registrada",
    "inventario_cancelar_pilhas": "pilhas_cancelada", "inventario_upgrade": "upgrade_registrado",
    "inventario_anexar_termo": "termo_anexado", "inventario_desconsiderar_anexo": "anexo_desconsiderado",
    "inventario_situacao": "situacao_colaborador", "inventario_importar": "planilha_importada",
    "estoque_criar": "estoque_item_cadastrado", "estoque_editar": "estoque_item_editado",
    "estoque_movimentar": "estoque_movimentado", "estoque_arquivar": "estoque_item_arquivado",
    "estoque_descartar": "descarte_registrado", "perguntar_assistente": "assistente_consultado",
    # leitura de dados pessoais e exportações
    "baixar_pdf": "termo_pdf_aberto", "inventario_ver_anexo": "anexo_aberto", "inventario_termo": "termo_controle_aberto",
    "ver_comparativo": "comparativo_aberto", "api_inventario_colaborador": "colaborador_consultado",
    "dados_colaborador": "colaborador_m365_consultado", "inventario_exportar": "exportacao_csv",
    "estoque_exportar": "exportacao_csv", "inventario_modelo": "exportacao_csv",
    # usuários (o sucesso é registrado na própria rota; aqui ficam as tentativas recusadas)
    "api_usuarios_incluir": "usuario_incluido", "api_usuarios_editar": "usuario_editado",
    "api_usuarios_ativo": "usuario_status", "api_usuarios_senha": "senha_link_enviado",
}
ROTAS_SEM_AUDITORIA = {"static", "webhook_d4sign", "api_auditoria"}


def _alvo_da_rota(endpoint, args):
    """Nome legível do que foi alterado ou consultado (colaborador, item do estoque, arquivo)."""
    try:
        if "id_" in args and endpoint.startswith(("inventario_", "api_inventario")):
            c = inventario.ler()["colaboradores"].get(args["id_"]) or {}
            nome = c.get("nome") or args["id_"]
            item = next((i for i in c.get("itens", []) if i.get("id") == args.get("item_id")), None)
            return nome + (f" · {item.get('tipo', '')} {item.get('marca_modelo', '')} {item.get('patrimonio', '')}".rstrip()
                           if item else "")
        if "linha_id" in args:
            l = next((x for x in estoque.ler()["linhas"] if x["id"] == args["linha_id"]), None)
            return estoque.nome_linha(l) if l else args["linha_id"]
        if "nome" in args:
            return args["nome"]
        if "id_" in args:
            return args["id_"]
    except Exception:
        pass
    return ""


@app.after_request
def auditar_requisicao(resp):
    """Registro automático: toda alteração (POST) e toda leitura de dado pessoal/exportação de quem está logado."""
    try:
        endpoint, usuario = request.endpoint or "", g.get("usuario")
        if not usuario or g.get("auditado") or endpoint in ROTAS_SEM_AUDITORIA:
            return resp
        acao = AUDITORIA_POR_ROTA.get(endpoint)
        if not acao and request.method != "POST":
            return resp
        acao = acao or "requisicao"
        status = resp.status_code
        resultado = "sucesso" if status < 400 else ("negado" if status in (401, 403) else "falha")
        detalhes = {}
        if request.method == "POST":
            corpo = request.get_json(silent=True)
            if isinstance(corpo, dict):
                detalhes["dados"] = corpo
            elif request.files:
                detalhes["arquivo"] = ", ".join(f.filename or "" for f in request.files.values())
        if request.args:
            detalhes["filtros"] = request.args.to_dict()
        if status >= 400 and resp.is_json and not resp.direct_passthrough:
            j = resp.get_json(silent=True) or {}
            detalhes["erro"] = j.get("erro") or "; ".join(j.get("erros") or []) or f"HTTP {status}"
        elif status >= 400:
            detalhes["erro"] = f"HTTP {status}"
        _auditar(acao, resultado=resultado, alvo=_alvo_da_rota(endpoint, request.view_args or {}), **detalhes)
    except Exception:
        app.logger.exception("Falha no registro automático de auditoria (%s)", request.path)
    return resp


def _leitores_auditoria():
    """AUDITORIA_LEITORES no .env: e-mails que podem ver a auditoria (vazio = só administradores)."""
    return {e.strip().lower() for e in (os.environ.get("AUDITORIA_LEITORES") or "").replace(";", ",").split(",") if e.strip()}


def _pode_ler_auditoria(email):
    """Auditoria: os e-mails de AUDITORIA_LEITORES; sem a lista, só quem tem perfil de administrador."""
    leitores = _leitores_auditoria()
    if leitores:
        return acesso.normalizar(email) in leitores and acesso.permitido(email)
    return acesso.e_admin(email)


def _exigir_leitor_auditoria():
    if not _pode_ler_auditoria(g.usuario["email"]):
        _auditar_seguro("acesso_negado", resultado="negado", tela="Auditoria")
        abort(403)


def _exigir_dados_pessoais(tela):
    """PDF de termo, termo anexado e exportação CSV: administrador ou permissão "ver termos e dados pessoais"."""
    if not acesso.pode_ver_termos(g.usuario["email"]):
        _auditar_seguro("acesso_negado", resultado="negado", tela=tela)
        abort(403)


def mascarar_cpf(cpf):
    """CPF só com os 6 dígitos do meio (***.456.789-**), o mesmo formato do log de exclusão. Vazio fica vazio."""
    d = so_digitos(cpf)
    if len(d) == 11:
        return f"***.{d[3:6]}.{d[6:9]}-**"
    return "***" if d else ""


def _cpf_para_tela(cpf):
    """CPF completo para quem pode ver termos e dados pessoais; mascarado para os demais."""
    return cpf if g.usuario["ve_termos"] else mascarar_cpf(cpf)


# Telefone e endereço do Microsoft 365 (diretorio.colaborador): só com a permissão "ver termos e dados pessoais"
CAMPOS_CONTATO_M365 = ("telefone", "cep", "logradouro", "numero", "complemento", "bairro", "cidade", "uf")


def _ocultar_contato(dados, tela):
    """Sem a permissão: tira telefone e endereço (a tela continua; a pessoa digita à mão) e registra a recusa."""
    if g.usuario["ve_termos"] or not dados:
        return dados
    _auditar_seguro("acesso_negado", resultado="negado", tela=tela, detalhe="telefone e endereço ocultos")
    return {**{k: v for k, v in dados.items() if k not in CAMPOS_CONTATO_M365}, "dados_ocultos": True}


def dias_para_vencer_segredo():
    """Dias até vencer o GRAPH_CLIENT_SECRET (GRAPH_SECRET_VENCE no .env), ou None se faltar mais de 30."""
    try:
        vence = date.fromisoformat(os.environ.get("GRAPH_SECRET_VENCE", "").strip())
    except ValueError:
        return None
    dias = (vence - datetime.now(gerador.FUSO).date()).days
    return dias if dias <= 30 else None


# Tela do menu de cada página: define as perguntas sugeridas e o contexto do assistente de IA
TELA_POR_ROTA = {"index": "novo", "termos": "termos", "pagina_comparar": "comparar", "ver_comparativo": "comparativo",
                 "controle_ativos": "controle", "pagina_estoque": "estoque", "pagina_auditoria": "auditoria"}


def _assistente_da_pagina():
    """Balão de IA em todas as páginas de quem está logado (só com GROQ_API_KEY no .env)."""
    if not g.get("usuario") or not assistente.ativo():
        return None
    nome = TELA_POR_ROTA.get(request.endpoint, "geral")
    return {"tela": nome, "ref": (request.view_args or {}).get("id_", ""), **assistente.tela(nome)}


@app.context_processor
def _usuario_nos_templates():
    g.nonce = secrets.token_urlsafe(16)  # libera só os <script> inline das nossas páginas (CSP)
    return {"usuario": g.get("usuario"), "nonce": g.nonce, "ia": _assistente_da_pagina(),
            "segredo_vence_em": dias_para_vencer_segredo() if g.get("usuario") else None,
            "estoque_alertas": estoque.contar_alertas() if g.get("usuario") else 0}


@app.after_request
def cabecalhos_seguranca(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")  # a prévia do PDF abre num iframe do próprio site
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    if resp.mimetype == "text/html":
        resp.headers.setdefault("Content-Security-Policy", "; ".join([
            "default-src 'self'", f"script-src 'self' 'nonce-{g.get('nonce', '')}'",
            # fontes servidas pelo próprio site; <style> injetado é bloqueado. Os atributos style="" das telas
            # continuam liberados (style-src-attr) até virarem classes no site.css.
            "style-src 'self'", "style-src-elem 'self'", "style-src-attr 'unsafe-inline'", "font-src 'self'",
            "img-src 'self' data: blob:", "frame-src 'self' blob:", "frame-ancestors 'self'", "form-action 'self'", "base-uri 'none'",
            "object-src 'none'"]))
    # Última barreira: telas e respostas da API nunca mostram chave do .env (ex.: erro de serviço externo)
    if (not resp.direct_passthrough and not resp.is_streamed
            and resp.mimetype in ("application/json", "text/html", "text/plain", "text/csv")):
        corpo = resp.get_data(as_text=True)
        limpo = segredos.mascarar(corpo)
        if limpo != corpo:
            resp.set_data(limpo)
    if request.endpoint != "static":
        resp.headers.setdefault("Cache-Control", "no-store")  # páginas e PDFs têm CPF/RG: nada no cache do navegador
    return resp


def _proximo_seguro(destino):
    """Só volta para páginas deste site (evita redirecionar para outro domínio)."""
    if destino and destino.startswith("/") and not destino.startswith("//") and "\\" not in destino:
        return destino  # "/\outro.com" também é lido como outro domínio pelo navegador
    return url_for("index")


def _entrar(email):
    proximo = session.get("proximo")
    session.clear()
    session.permanent = True
    session.update(usuario=email, versao=acesso.versao(email), sid=secrets.token_hex(6))  # sid liga os eventos da sessão
    _auditar_seguro("login_concluido", por=email)
    try:
        acesso.registrar_acesso(email)
    except OSError:
        app.logger.exception("Falha ao gravar o último acesso de %s", email)
    return redirect(_proximo_seguro(proximo))


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.usuario:
        return redirect(url_for("index"))
    erro, email = None, ""
    if request.method == "GET":
        session["proximo"] = request.args.get("proximo", "")
    else:
        email = acesso.normalizar(request.form.get("email"))
        try:
            acesso.autenticar(email, request.form.get("senha", ""), ip=_ip_cliente())
            destino = acesso.enviar_codigo("login", email)
            session.update(pre_login=email, pre_login_em=datetime.now().timestamp(), destino_codigo=destino)
            _auditar_seguro("login_senha_ok", por=email)
            return redirect(url_for("login_codigo"))
        except acesso.ErroAcesso as e:
            erro = str(e)
            quem = {"por": email[:120] or "(em branco)",
                    "por_nome": acesso.nome(email) if acesso.permitido(email) else "Desconhecido"}
            _auditar_seguro("login_falhou", resultado="negado", erro=erro, **quem)
            if isinstance(e, acesso.ErroBloqueio) and e.novo:
                _auditar_seguro("login_bloqueado", resultado="negado", erro=erro,
                                escopo="só este computador (IP)" if e.escopo == "ip" else "conta inteira (vários IPs)",
                                minutos=acesso.BLOQUEIO_SEG // 60, **quem)
    return render_template("acesso.html", etapa="login", erro=erro, email=email)


def _pre_login():
    """E-mail que já passou pela senha e espera o código (vale 10 minutos)."""
    email, quando = session.get("pre_login"), session.get("pre_login_em", 0)
    if email and datetime.now().timestamp() - quando < acesso.VALIDADE_SEG:
        return email
    return None


@app.route("/login/codigo", methods=["GET", "POST"])
def login_codigo():
    email = _pre_login()
    if not email:
        return redirect(url_for("login"))
    erro = None
    if request.method == "POST":
        try:
            acesso.conferir_codigo("login", email, request.form.get("codigo", ""))
            return _entrar(email)
        except acesso.ErroAcesso as e:
            erro = str(e)
            _auditar_seguro("login_codigo_invalido", resultado="negado", por=email, erro=erro)
    return render_template("acesso.html", etapa="codigo", erro=erro, destino=session.get("destino_codigo"),
                           aviso=request.args.get("reenviado") and "Enviamos um novo código.")


@app.post("/login/codigo/reenviar")
def login_reenviar():
    email = _pre_login()
    if not email:
        return redirect(url_for("login"))
    try:
        acesso.enviar_codigo("login", email)
        session["pre_login_em"] = datetime.now().timestamp()
    except acesso.ErroAcesso as e:
        return render_template("acesso.html", etapa="codigo", erro=str(e), destino=session.get("destino_codigo"))
    return redirect(url_for("login_codigo", reenviado=1))


@app.route("/senha/esqueci", methods=["GET", "POST"])
def senha_esqueci():
    """Primeiro acesso / esqueci a senha. A resposta é a mesma para e-mail com e sem acesso (não revela quem tem
    acesso): os dois seguem para a tela do código. Só o e-mail com acesso recebe o código; para o outro,
    acesso.simular_codigo guarda um código que ninguém recebe. A auditoria continua distinguindo os dois casos."""
    erro, email = None, ""
    if request.method == "POST":
        email = acesso.normalizar(request.form.get("email"))
        if not acesso.RE_EMAIL.match(email):
            erro = "Informe um e-mail válido."
        if not acesso.permitido(email):
            _auditar_seguro("senha_pedido_recusado", resultado="negado", por=email[:120] or "(em branco)",
                            por_nome="Desconhecido")
        if not erro:
            try:
                if acesso.permitido(email):
                    destino = acesso.enviar_codigo("senha", email)
                    _auditar_seguro("senha_codigo_solicitado", por=email)
                else:
                    destino = acesso.simular_codigo("senha", email)
                session.update(reset_email=email, destino_codigo=destino)
                return redirect(url_for("senha_nova"))
            except acesso.ErroAcesso as e:
                erro = str(e)  # "Aguarde N s" vale igual para os dois; falha no envio do e-mail aparece aqui
    return render_template("acesso.html", etapa="esqueci", erro=erro, email=email)


@app.route("/senha/nova", methods=["GET", "POST"])
def senha_nova():
    email = session.get("reset_email")
    if not email:
        return redirect(url_for("senha_esqueci"))
    erro = None
    if request.method == "POST":
        senha, confirmacao = request.form.get("senha", ""), request.form.get("confirmacao", "")
        try:
            acesso.validar_senha(senha, confirmacao)  # antes do código, para não gastar tentativa à toa
        except acesso.ErroAcesso as e:
            erro = str(e)
        else:
            try:
                acesso.conferir_codigo("senha", email, request.form.get("codigo", ""))
                if not acesso.permitido(email):  # o código simulado nunca confere; é só uma segunda barreira
                    raise acesso.ErroAcesso("Código incorreto.")
                acesso.definir_senha(email, senha)
                app.logger.warning("Senha definida para %s", email)
                _auditar_seguro("senha_definida", por=email)
                return _entrar(email)  # o código provou que a pessoa tem acesso ao e-mail
            except acesso.ErroAcesso as e:
                erro = str(e)
                _auditar_seguro("senha_codigo_invalido", resultado="negado", por=email, erro=erro)
    return render_template("acesso.html", etapa="nova_senha", erro=erro, destino=session.get("destino_codigo"),
                           senha_min=acesso.SENHA_MIN,
                           aviso=request.args.get("reenviado") and "Se o e-mail tiver acesso ao sistema, enviamos um novo código.")


@app.post("/senha/reenviar")
def senha_reenviar():
    email = session.get("reset_email")
    if not email:
        return redirect(url_for("senha_esqueci"))
    try:  # mesma resposta para e-mail com e sem acesso (veja senha_esqueci)
        if acesso.permitido(email):
            acesso.enviar_codigo("senha", email)
        else:
            acesso.simular_codigo("senha", email)
    except acesso.ErroAcesso as e:
        return render_template("acesso.html", etapa="nova_senha", erro=str(e), destino=session.get("destino_codigo"),
                               senha_min=acesso.SENHA_MIN)
    return redirect(url_for("senha_nova", reenviado=1))


@app.post("/sair")
def sair():
    _auditar_seguro("logout")
    session.clear()
    return redirect(url_for("login"))


@app.route("/senha/definir/<token>", methods=["GET", "POST"])
def senha_link(token):
    """Link do e-mail (convite ou redefinição enviada pelo administrador): cria a senha e já entra."""
    erro, email = None, None
    try:
        email = acesso.dono_do_link(token)
    except acesso.ErroAcesso as e:
        erro = str(e)
        if request.method == "POST":
            _auditar_seguro("senha_link_invalido", resultado="negado", por="anônimo", erro=erro)
        return render_template("acesso.html", etapa="link", erro=erro, link_valido=False, senha_min=acesso.SENHA_MIN)
    if request.method == "POST":
        try:
            acesso.usar_link(token, request.form.get("senha", ""), request.form.get("confirmacao", ""))
            _auditar_seguro("senha_definida", por=email, status="pelo link enviado por e-mail")
            return _entrar(email)
        except acesso.ErroAcesso as e:
            erro = str(e)
    return render_template("acesso.html", etapa="link", erro=erro, link_valido=True, senha_min=acesso.SENHA_MIN,
                           nome_link=acesso.nome(email).split()[0], email=email)


# ---------------------------------------------------------------- minha conta e usuários
@app.get("/conta")
def minha_conta():
    u = acesso.cadastro().get(g.usuario["email"], {})
    acessos = [{**r, "em_br": _hora_br(r.get("em"))}
               for r in auditoria.consultar(usuario=g.usuario["email"], categoria_="acesso", por_pagina=10)["registros"]]
    return render_template("conta.html", pagina="conta", conta=u, perfis=acesso.PERFIS, acessos=acessos,
                           senha_min=acesso.SENHA_MIN, alterada_br=_hora_br(u.get("alterada_em")),
                           ultimo_acesso_br=_hora_br(u.get("ultimo_acesso")))


@app.post("/api/conta/senha")
def api_conta_senha():
    b = _corpo()
    try:
        versao = acesso.trocar_senha(g.usuario["email"], b.get("senha_atual"), b.get("senha_nova"), b.get("confirmacao"))
    except acesso.ErroAcesso as e:
        _auditar_seguro("senha_alterada", resultado="negado", erro=str(e))
        return jsonify({"ok": False, "erro": str(e)}), 400
    session["versao"] = versao  # esta sessão continua; as outras caem
    _auditar_seguro("senha_alterada")
    return jsonify({"ok": True})


def _exigir_admin():
    if not g.usuario.get("admin"):
        _auditar_seguro("acesso_negado", resultado="negado", tela="Usuários")
        abort(403)


def _url_externa(endpoint, **valores):
    """Endereço completo para links em e-mail (convite e troca de senha).

    Produção: sempre SITE_URL_PUBLICA (obrigatória na subida). Nunca o cabeçalho Host: quem o forja faria o
    e-mail oficial levar o link (com o token) para outro site. Desenvolvimento sem SITE_URL_PUBLICA: o endereço
    local pelo qual o site foi acessado.
    """
    base = os.environ.get("SITE_URL_PUBLICA", "").strip().rstrip("/")
    if not base:
        if configuracao.modo_producao():
            raise RuntimeError("SITE_URL_PUBLICA não configurada")  # a subida já recusa; aqui é só garantia
        base = request.host_url.rstrip("/")
    return base + url_for(endpoint, **valores)


def _emails_m365():
    """E-mails com conta ativa e licenciada no M365 (None se o Graph não responder)."""
    try:
        return {(c.get("email") or "").lower() for c in diretorio.listar_todos()}
    except Exception:
        app.logger.warning("Usuários: não foi possível consultar o Microsoft 365")
        return None


def _usuarios_tela():
    m365 = _emails_m365()
    lista = []
    for u in acesso.cadastro().values():
        if not u["ativo"]:
            situacao = "inativo"
        elif u["link_tipo"]:
            situacao = "link"
        elif not u["senha"]:
            situacao = "sem_senha"
        else:
            situacao = "ativo"
        lista.append({**{k: v for k, v in u.items() if k != "versao"}, "situacao": situacao,
                      "eu": u["email"] == g.usuario["email"], "perfil_rotulo": acesso.PERFIS[u["perfil"]],
                      "m365": None if m365 is None else u["email"] in m365,
                      "ultimo_acesso_br": _hora_br(u["ultimo_acesso"]), "alterada_br": _hora_br(u["alterada_em"]),
                      "criado_br": _hora_br(u["criado_em"]), "inativado_br": _hora_br(u["inativado_em"]),
                      "link_expira_br": datetime.fromtimestamp(u["link_expira"], gerador.FUSO).strftime("%d/%m/%Y %H:%M")
                      if u["link_expira"] else ""})
    ordem = {"ativo": 0, "link": 1, "sem_senha": 1, "inativo": 2}
    lista.sort(key=lambda u: (ordem[u["situacao"]], u["nome"].lower()))
    return lista


@app.get("/usuarios")
def pagina_usuarios():
    _exigir_admin()
    return render_template("usuarios.html", pagina="usuarios", usuarios=_usuarios_tela(), perfis=acesso.PERFIS,
                           dominios=acesso._dominios(), validade=acesso.VALIDADE_LINK_HORAS)


@app.get("/api/usuarios")
def api_usuarios():
    _exigir_admin()
    return jsonify({"ok": True, "usuarios": _usuarios_tela()})


def _mandar_link(email, tipo, bloquear=False):
    token = acesso.gerar_link(email, tipo, g.usuario["email"], bloquear_senha=bloquear)
    return acesso.enviar_link(email, tipo, _url_externa("senha_link", token=token), g.usuario["nome"])


@app.post("/api/usuarios")
def api_usuarios_incluir():
    _exigir_admin()
    b = _corpo()
    try:
        u = acesso.incluir(b, g.usuario["email"])
    except acesso.ErroAcesso as e:
        return jsonify({"ok": False, "erro": str(e)}), 400
    _auditar_seguro("usuario_incluido", alvo=f"{u['nome']} <{u['email']}>",
                    status=f"perfil {acesso.PERFIS[u['perfil']]}; libera comparativos: {'sim' if u['libera_comparativo'] else 'não'}; "
                           f"vê termos e dados pessoais: {'sim' if u['pode_ver_termos'] else 'não'}")
    aviso = ""
    if b.get("enviar_convite") is True:
        try:
            destino = _mandar_link(u["email"], "convite")
            _auditar_seguro("senha_link_enviado", alvo=u["email"], status="convite", destino=destino)
            aviso = f"Convite enviado para {destino}."
        except acesso.ErroAcesso as e:
            _auditar_seguro("senha_link_enviado", resultado="falha", alvo=u["email"], erro=str(e))
            aviso = f"Usuário incluído, mas o convite não foi enviado: {e}"
    return jsonify({"ok": True, "aviso": aviso, "usuarios": _usuarios_tela()})


_ROTULO_CAMPO_USUARIO = {"nome": "nome", "perfil": "perfil", "libera_comparativo": "pode liberar comparativos",
                         "pode_ver_termos": "pode ver termos e dados pessoais"}


def _valor_usuario(campo, valor):
    if campo == "perfil":
        return acesso.PERFIS.get(valor, valor)
    if campo in ("libera_comparativo", "pode_ver_termos"):
        return "Sim" if valor else "Não"
    return valor


@app.post("/api/usuarios/<email>")
def api_usuarios_editar(email):
    _exigir_admin()
    try:
        mudancas = acesso.editar(email, _corpo(), g.usuario["email"])
    except acesso.ErroAcesso as e:
        return jsonify({"ok": False, "erro": str(e)}), 400
    if mudancas:
        _auditar_seguro("usuario_editado", alvo=acesso.normalizar(email),
                        status="; ".join(f"{_ROTULO_CAMPO_USUARIO[k]}: {_valor_usuario(k, v['de'])} → {_valor_usuario(k, v['para'])}"
                                         for k, v in mudancas.items()))
    return jsonify({"ok": True, "usuarios": _usuarios_tela()})


@app.post("/api/usuarios/<email>/ativo")
def api_usuarios_ativo(email):
    _exigir_admin()
    b = _corpo()
    ativo, motivo = b.get("ativo") is True, str(b.get("motivo") or "").strip()[:300]
    if not ativo and len(motivo) < 5:
        return jsonify({"ok": False, "erro": "Informe o motivo da inativação."}), 400
    try:
        acesso.definir_ativo(email, ativo, g.usuario["email"])
    except acesso.ErroAcesso as e:
        return jsonify({"ok": False, "erro": str(e)}), 400
    _auditar_seguro("usuario_reativado" if ativo else "usuario_inativado", alvo=acesso.normalizar(email), motivo=motivo)
    return jsonify({"ok": True, "usuarios": _usuarios_tela()})


@app.post("/api/usuarios/<email>/senha")
def api_usuarios_senha(email):
    """Envia o link de convite (quem ainda não tem senha) ou de redefinição."""
    _exigir_admin()
    b = _corpo()
    u = acesso.cadastro().get(acesso.normalizar(email))
    if not u:
        return jsonify({"ok": False, "erro": "Usuário não encontrado."}), 404
    tipo = "redefinicao" if u["senha"] else "convite"
    bloquear = b.get("bloquear") is True and tipo == "redefinicao"
    if bloquear and u["email"] == g.usuario["email"]:
        return jsonify({"ok": False, "erro": "Para a sua própria senha, use Minha conta."}), 400
    try:
        destino = _mandar_link(u["email"], tipo, bloquear)
    except acesso.ErroAcesso as e:
        return jsonify({"ok": False, "erro": str(e)}), 400
    _auditar_seguro("senha_link_enviado", alvo=u["email"], destino=destino,
                    status=("convite" if tipo == "convite" else "redefinição")
                    + ("; senha atual bloqueada e sessões encerradas" if bloquear else ""))
    return jsonify({"ok": True, "aviso": f"Link enviado para {destino}.", "usuarios": _usuarios_tela()})


_trava_registros = threading.Lock()  # o waitress atende várias requisições ao mesmo tempo


def _salvar_registro(caminho, dados):
    """Grava o .json de forma atômica (arquivo temporário + troca)."""
    tmp = caminho + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(segredos.mascarar_obj(dados), f, ensure_ascii=False, indent=2)  # ex.: erro da D4Sign com chave
    os.replace(tmp, caminho)


def _ler_registro(caminho):
    with open(caminho, encoding="utf-8") as f:
        return json.load(f)


def _responsavel_do_registro(registro):
    """Responsável da Empresa escolhido no termo. Termos antigos (sem a escolha) continuam com quem
    já aparecia como signatário (a Paula); só sem nenhuma pista usa o padrão atual."""
    if registro.get("responsavel_empresa"):
        return registro["responsavel_empresa"]
    anteriores = (registro.get("d4sign") or {}).get("signatarios") or []
    for e in anteriores[1:]:
        if d4sign.responsavel_valido(e):
            return e
    return "paula@empresa.com.br" if d4sign.responsavel_valido("paula@empresa.com.br") else d4sign.email_empresa()


def _enviar_d4sign(registro, caminho_pdf, progresso=None):
    """Envia (ou continua o envio) e devolve o bloco "d4sign" do registro."""
    nome = registro["dados"]["colaborador"]["nome"]
    try:
        tipo = registro["dados"].get("tipo_termo") or "entrega"
        return d4sign.enviar_para_assinatura(caminho_pdf, registro["email_colaborador"], nome, progresso,
                                             devolucao=tipo == "devolucao",
                                             email_responsavel=_responsavel_do_registro(registro))
    except d4sign.ErroEnvio as e:  # o PDF continua disponível mesmo se o envio falhar
        return {"enviado": False, "erro": str(e), **e.progresso}
    except Exception as e:
        return {"enviado": False, "erro": str(e), **(progresso or {})}

TIPOS_ATIVO, ACESSORIOS, ESTADOS = gerador.TIPOS_ATIVO, gerador.ACESSORIOS, gerador.ESTADOS
MAX_FOTOS_EQUIPAMENTO, MAX_FOTOS_SERIE = 6, 3
MAX_BYTES_FOTO = 4 * 1024 * 1024
app.config["MAX_CONTENT_LENGTH"] = 80 * 1024 * 1024  # as fotos vêm junto no JSON
RE_FOTO = re.compile(r"^data:image/(jpeg|png);base64,[A-Za-z0-9+/=]+$")


class DadosInvalidos(ValueError):
    pass


@app.errorhandler(413)
def grande_demais(_):
    return jsonify({"ok": False, "erros": ["As fotos enviadas são grandes demais. Envie menos fotos."]}), 413


def so_digitos(s):
    return re.sub(r"\D", "", s or "")


def cpf_valido(cpf):
    d = so_digitos(cpf)
    if len(d) != 11 or d == d[0] * 11:
        return False
    for n in (9, 10):
        soma = sum(int(d[i]) * (n + 1 - i) for i in range(n))
        if (soma * 10 % 11) % 10 != int(d[n]):
            return False
    return True


def _txt(d, chave, limite=300):
    """Texto de um campo (vazio se ausente); outro tipo de dado é recusado."""
    v = d.get(chave)
    if v is None:
        return ""
    if not isinstance(v, str):
        raise DadosInvalidos(chave)
    return v.strip()[:limite]


def _dict(v):
    if v is None:
        return {}
    if not isinstance(v, dict):
        raise DadosInvalidos("objeto")
    return v


def _lista(v):
    if v is None:
        return []
    if not isinstance(v, list):
        raise DadosInvalidos("lista")
    return v


def _validar_checklist(n, a, erros):
    """Checklist do Anexo I de um ativo -> formato limpo usado pelo gerador."""
    ck = _dict(a.get("checklist"))
    limpo = {}
    for grupo, itens, validos, ruim in (("fisico", gerador.CHECK_FISICO, gerador.STATUS_FISICO, "avaria"),
                                        ("funcional", gerador.CHECK_FUNCIONAL, gerador.STATUS_FUNCIONAL, "falha")):
        g = _dict(ck.get(grupo))
        limpo[grupo] = {}
        for chave, rotulo in itens:
            it = _dict(g.get(chave))
            status, obs = _txt(it, "status"), _txt(it, "obs", 200)
            if status not in validos:
                erros.append(f"Ativo {n}: marque o status de “{rotulo}”.")
            elif status == ruim and not obs:
                erros.append(f"Ativo {n}: descreva o problema em “{rotulo}” (campo Observação).")
            limpo[grupo][chave] = {"status": status, "obs": obs}
    seg = _dict(ck.get("seguranca"))
    itens = _dict(seg.get("itens"))
    limpo["seguranca"] = {"na": seg.get("na") is True,
                          "itens": {k: itens.get(k) is True for k, _ in gerador.CHECK_SEGURANCA}}
    return limpo


def _validar_fotos(n, a, chave, maximo, nome, erros, rotulo="Ativo"):
    fotos = _lista(a.get(chave))
    if len(fotos) > maximo:
        erros.append(f"{rotulo} {n}: no máximo {maximo} {nome}.")
    for f in fotos:
        if not isinstance(f, str) or not RE_FOTO.match(f):
            erros.append(f"{rotulo} {n}: {nome} em formato inválido (use JPG ou PNG).")
            return []
        if len(f) * 3 // 4 > MAX_BYTES_FOTO:
            erros.append(f"{rotulo} {n}: uma das {nome} é grande demais.")
            return []
    return fotos[:maximo]


def validar(payload):
    """Confere o formulário e devolve (erros, dados limpos para o gerador)."""
    try:
        return _validar(payload)
    except DadosInvalidos:
        return ["Dados inválidos."], None


def _validar(payload):
    erros = []
    c = payload.get("colaborador")
    if not isinstance(c, dict) or not all(isinstance(v, str) for v in c.values()):
        return ["Dados inválidos."], None
    ativos_in, acess_in = _lista(payload.get("ativos")), _lista(payload.get("acessorios"))
    tipo_termo = payload.get("tipo_termo")
    if tipo_termo not in gerador.TIPOS_TERMO:
        erros.append("Escolha se o termo é de entrega ou de devolução de ativos.")
    for campo, nome in [("nome", "Nome"), ("cpf", "CPF"), ("rg", "RG"), ("cep", "CEP"),
                        ("logradouro", "Rua"), ("numero", "Número"), ("cidade", "Cidade"), ("uf", "UF"),
                        ("data_inicio", "Data de início"), ("email", "E-mail")]:
        if not str(c.get(campo, "")).strip():
            erros.append(f"{nome} é obrigatório.")
    if c.get("uf") and c["uf"].strip().upper() not in gerador.UFS:
        erros.append("UF inválida.")
    if c.get("cpf") and not cpf_valido(c["cpf"]):
        erros.append("CPF inválido.")
    if c.get("cep") and len(so_digitos(c["cep"])) != 8:
        erros.append("CEP deve ter 8 dígitos.")
    if c.get("email") and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", c["email"]):
        erros.append("E-mail inválido.")
    resp = payload.get("responsavel_empresa")
    if resp is not None and not (isinstance(resp, str) and d4sign.responsavel_valido(resp)):
        # um único e-mail da lista: nunca dois responsáveis no mesmo termo
        erros.append("Escolha um (e só um) responsável da Empresa para assinar como testemunha.")
    if c.get("data_inicio"):
        try:
            datetime.strptime(c["data_inicio"], "%Y-%m-%d")
        except ValueError:
            erros.append("Data de início inválida.")

    if not ativos_in and not acess_in:
        erros.append("Inclua ao menos um ativo ou um acessório.")

    ativos = []
    for i, a in enumerate(ativos_in, 1):
        a = _dict(a)
        item = {k: _txt(a, k) for k in ("tipo", "marca_modelo", "patrimonio", "estado")}
        if item["tipo"] not in TIPOS_ATIVO:
            erros.append(f"Ativo {i}: escolha o tipo de ativo.")
        if not item["marca_modelo"]:
            erros.append(f"Ativo {i}: Marca/Modelo é obrigatório.")
        if item["estado"] not in ESTADOS:
            erros.append(f"Ativo {i}: escolha o estado de conservação.")
        item["checklist"] = _validar_checklist(i, a, erros)
        item["fotos_equipamento"] = _validar_fotos(i, a, "fotos_equipamento", MAX_FOTOS_EQUIPAMENTO,
                                                   "fotos do equipamento", erros)
        item["fotos_serie"] = _validar_fotos(i, a, "fotos_serie", MAX_FOTOS_SERIE,
                                             "fotos do número de série", erros)
        ativos.append(item)

    acessorios = []
    for i, x in enumerate(acess_in, 1):
        x = _dict(x)
        item = {k: _txt(x, k) for k in ("tipo", "descricao", "marca_modelo", "patrimonio", "estado")}
        item["obs"] = _txt(x, "obs", 200)
        if item["tipo"] not in ACESSORIOS:
            erros.append(f"Acessório {i}: escolha o tipo de acessório.")
        elif item["tipo"] == "Outro" and not item["descricao"]:
            erros.append(f"Acessório {i}: descreva qual é o acessório.")
        if item["estado"] not in ESTADOS:
            erros.append(f"Acessório {i}: escolha o estado de conservação.")
        q = x.get("quantidade", 1)
        if isinstance(q, str) and q.strip().isdigit():
            q = int(q)
        if not isinstance(q, int) or isinstance(q, bool) or not 1 <= q <= 99:
            erros.append(f"Acessório {i}: quantidade deve ser de 1 a 99.")
            q = 1
        item["quantidade"] = q
        item["fotos_equipamento"] = _validar_fotos(i, x, "fotos_equipamento", MAX_FOTOS_EQUIPAMENTO,
                                                   "fotos do acessório", erros, "Acessório")
        item["fotos_serie"] = _validar_fotos(i, x, "fotos_serie", MAX_FOTOS_SERIE,
                                             "fotos do número de série", erros, "Acessório")
        acessorios.append(item)

    colaborador = {k: _txt(c, k) for k in ("nome", "cpf", "rg", "telefone", "cep", "logradouro", "numero",
                                            "complemento", "bairro", "cidade", "uf", "data_inicio")}
    colaborador["uf"] = colaborador["uf"].upper()
    colaborador["endereco"] = gerador.montar_endereco(colaborador)  # linha "Endereço:" do termo
    dados = {"tipo_termo": tipo_termo, "colaborador": colaborador, "ativos": ativos, "acessorios": acessorios}
    return erros, dados


def _sem_fotos(dados):
    """Cópia para o registro .json: as fotos já estão no PDF, guardamos só a quantidade."""
    contar = lambda i: {**i, "fotos_equipamento": len(i.get("fotos_equipamento") or []),
                        "fotos_serie": len(i.get("fotos_serie") or [])}
    return {**dados, "ativos": [contar(a) for a in dados["ativos"]],
            "acessorios": [contar(x) for x in dados.get("acessorios", [])]}


def _slug(nome):
    s = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_") or "sem_nome"


def nome_arquivo(nome, tipo_termo="entrega"):
    prefixo = gerador.TIPOS_TERMO[tipo_termo]["arquivo"]
    return f"{prefixo}_{_slug(nome)}_{datetime.now(gerador.FUSO):%Y%m%d_%H%M%S}"


@app.get("/api/cep/<valor>")
def buscar_cep(valor):
    """Endereço pelo CEP (BrasilAPI), consultado pelo servidor para respeitar o login do site."""
    try:
        return jsonify({"ok": True, **cep.consultar(valor)})
    except ValueError as e:
        return jsonify({"ok": False, "erro": str(e)}), 400
    except cep.CepNaoEncontrado:
        return jsonify({"ok": False, "erro": "CEP não encontrado. Confira o número ou preencha o endereço à mão."}), 404
    except RuntimeError as e:
        app.logger.warning("Consulta de CEP falhou: %s", e)
        return jsonify({"ok": False, "erro": "Serviço de CEP indisponível agora. Preencha o endereço à mão."}), 502


@app.get("/api/colaboradores")
def buscar_colaboradores():
    """Contas do Microsoft 365 para o campo "Buscar no Microsoft 365" (veja diretorio.py)."""
    try:
        return jsonify({"ok": True, "colaboradores": diretorio.buscar(request.args.get("busca", ""))})
    except diretorio.ErroDiretorio as e:
        app.logger.warning("Busca no diretório falhou: %s", e)
        return jsonify({"ok": False, "erro": str(e)}), 502


@app.get("/api/colaboradores/<id_>")
def dados_colaborador(id_):
    """Dados do colaborador no Microsoft 365, menos CPF e RG (que não ficam no diretório).
    Telefone e endereço só para quem pode ver termos e dados pessoais (veja _ocultar_contato)."""
    try:
        dados = diretorio.colaborador(id_)
        app.logger.warning("Dados do colaborador %s consultados por %s", id_, g.usuario["email"])  # LGPD: quem viu
        return jsonify({"ok": True, **_ocultar_contato(dados, "Dados do colaborador (Microsoft 365)")})
    except ValueError as e:
        return jsonify({"ok": False, "erro": str(e)}), 404
    except diretorio.ErroDiretorio as e:
        app.logger.warning("Consulta ao diretório falhou: %s", e)
        return jsonify({"ok": False, "erro": str(e)}), 502


@app.get("/")
def index():
    return render_template("index.html", pagina="novo", tipos=TIPOS_ATIVO, acessorios=ACESSORIOS,
                           estados=ESTADOS, email_empresa=d4sign.email_empresa(),
                           responsaveis=[(e, d4sign.nome_responsavel(e)) for e in d4sign.responsaveis_empresa()],
                           check_fisico=gerador.CHECK_FISICO, check_funcional=gerador.CHECK_FUNCIONAL,
                           check_seguranca=gerador.CHECK_SEGURANCA, padroes=gerador.PADROES_CHECKLIST,
                           max_fotos={"equipamento": MAX_FOTOS_EQUIPAMENTO, "serie": MAX_FOTOS_SERIE},
                           ufs=gerador.UFS, modelos=inventario.modelos_por_tipo())


def _status_assinatura(d):
    """Mesmo texto da coluna "Assinatura" de termos.html."""
    if d.get("status") == "finalizado":
        return "Assinado"
    if d.get("status") in ("cancelado", "email_nao_entregue"):
        return {"cancelado": "Cancelado", "email_nao_entregue": "E-mail não entregue"}[d["status"]]
    return "Aguardando" if d.get("enviado") else "Falhou" if d.get("erro") else "Não enviado (V2)"


RE_DATA_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _filtros_auditoria_ia(ctx):
    """Filtros que a tela de Auditoria informa ao assistente (validados; sem filtro = últimos 30 dias, como a tela)."""
    ctx = ctx if isinstance(ctx, dict) else {}
    hoje = datetime.now(gerador.FUSO).date()
    f = {"de": (hoje - timedelta(days=30)).isoformat(), "ate": hoje.isoformat()} if not ctx else {}
    for chave in ("de", "ate"):
        if isinstance(ctx.get(chave), str) and RE_DATA_ISO.match(ctx[chave]):
            f[chave] = ctx[chave]
    if ctx.get("categoria") in auditoria.CATEGORIAS:
        f["categoria_"] = ctx["categoria"]
    if ctx.get("resultado") in (*auditoria.RESULTADOS, "problema"):
        f["resultado"] = ctx["resultado"]
    if ctx.get("criticidade") in auditoria.CRITICIDADES:
        f["criticidade_"] = ctx["criticidade"]
    if isinstance(ctx.get("usuario"), str) and ctx["usuario"].strip():
        f["usuario"] = ctx["usuario"].strip()[:160]
    if isinstance(ctx.get("q"), str) and ctx["q"].strip():
        f["texto"] = ctx["q"].strip()[:80]
    return f


def _operador(r):
    """Quem fez, para a IA: nome de quem usa o sistema; e-mails de fora não vão."""
    e = (r.get("por") or "").lower()
    if e in acesso.USUARIOS:
        return acesso.USUARIOS[e]
    return {"sistema": "Sistema", "d4sign": "D4Sign", "": "não identificado", "anônimo": "não identificado"}.get(
        e, "e-mail sem acesso ao sistema")


def _resumo_tela(tela, ref, ctx=None):
    """Números da tela aberta para o assistente de IA, sem nomes, CPF ou patrimônio."""
    if tela == "estoque":
        return assistente.resumo_estoque(estoque.visao(), ctx)
    if tela == "auditoria":
        if not _pode_ler_auditoria(g.usuario["email"]):
            return "Esta pessoa não tem acesso à auditoria: não comente dados da auditoria."
        filtros = _filtros_auditoria_ia(ctx)
        return assistente.resumo_auditoria(auditoria.consultar(**filtros, por_pagina=10), auditoria.verificar(),
                                           filtros, _operador)
    if tela == "termos":
        tipos, status = {}, {}
        for arq in os.listdir(SAIDA):
            if arq.endswith(".json"):
                try:
                    r = _ler_registro(os.path.join(SAIDA, arq))
                except (OSError, ValueError):
                    continue
                t = gerador.TIPOS_TERMO.get(r.get("dados", {}).get("tipo_termo") or "entrega", {}).get("rotulo", "?")
                s = _status_assinatura(r.get("d4sign", {}))
                tipos[t], status[s] = tipos.get(t, 0) + 1, status.get(s, 0) + 1
        return (f"Na lista agora: {sum(tipos.values())} termo(s). Por tipo: {tipos or 'nenhum'}. "
                f"Por status de assinatura: {status or 'nenhum'}.")
    if tela == "comparar":
        situacoes = {}
        pasta = _pasta_comparativos()
        for arq in os.listdir(pasta):
            if arq.endswith(".json"):
                try:
                    s = _situacao_final(_ler_registro(os.path.join(pasta, arq)))
                except (OSError, ValueError):
                    continue
                situacoes[s] = situacoes.get(s, 0) + 1
        return f"Comparativos já feitos, por situação: {situacoes or 'nenhum'}."
    if tela == "comparativo" and isinstance(ref, str) and RE_ID_COMPARATIVO.match(ref):
        caminho = os.path.join(_pasta_comparativos(), ref + ".json")
        if os.path.exists(caminho):
            r = _ler_registro(caminho)
            return "Este comparativo:\n" + assistente.resumo_comparativo(r, _situacao_final(r))
    return ""


@app.post("/api/assistente")
def perguntar_assistente():
    """Dúvidas para a IA conforme a tela aberta (veja assistente.py). Nada de dados pessoais vai junto."""
    corpo = request.get_json(silent=True)
    corpo = corpo if isinstance(corpo, dict) else {}
    tela = corpo.get("tela") if corpo.get("tela") in assistente.TELAS else "geral"
    try:
        resumo = _resumo_tela(tela, corpo.get("ref"), corpo.get("contexto"))
    except Exception:  # registro corrompido não pode impedir a resposta: a IA só fica sem o resumo da tela
        app.logger.exception("Assistente de IA: falha ao montar o resumo da tela %s", tela)
        resumo = ""
    try:
        resposta = assistente.perguntar(g.usuario["email"], corpo.get("mensagens"), corpo.get("contexto"),
                                        tela, resumo)
    except assistente.ErroAssistente as e:
        app.logger.warning("Assistente de IA: %s", e)
        return jsonify({"ok": False, "erro": str(e)}), e.status
    except Exception:
        app.logger.exception("Assistente de IA: erro inesperado")
        return jsonify({"ok": False, "erro": "Erro inesperado no assistente. Tente de novo; se continuar, "
                                             "avise o time de tecnologia."}), 500
    return jsonify({"ok": True, "resposta": resposta})


@app.get("/termos")
def termos():
    """Lista os termos já gerados, lendo os registros .json da pasta saida/.
    Sem a permissão "ver termos e dados pessoais": CPF mascarado, fora da busca, e sem o e-mail do colaborador."""
    ve = g.usuario["ve_termos"]
    assinados_fora = _termos_assinados_fora()
    lista = []
    for arq in sorted(os.listdir(SAIDA), reverse=True):
        if not arq.endswith(".json"):
            continue
        try:
            r = _ler_registro(os.path.join(SAIDA, arq))
        except (OSError, ValueError):
            continue
        c = r.get("dados", {}).get("colaborador", {})
        ativos = r.get("dados", {}).get("ativos", [])
        acessorios = r.get("dados", {}).get("acessorios", [])
        gerado = r.get("gerado_em", "")
        try:
            gerado = datetime.fromisoformat(gerado).strftime("%d/%m/%Y %H:%M")
        except ValueError:
            pass
        lista.append({
            "nome": c.get("nome", ""), "cpf": _cpf_para_tela(c.get("cpf", "")),
            "email": r.get("email_colaborador", "") if ve else "",
            "ativos": ativos, "gerado_em": gerado, "d4sign": r.get("d4sign", {}), "pdf": r.get("pdf", ""),
            "acessorios": [{**x, "nome": gerador.nome_acessorio(x)} for x in acessorios],
            "base": os.path.splitext(arq)[0],
            "bloqueio": _bloqueio_exclusao(r, os.path.splitext(arq)[0], assinados_fora),
            "assinado_fora": os.path.splitext(arq)[0] in assinados_fora,
            "tipo_termo": r.get("dados", {}).get("tipo_termo") or "entrega",  # termos antigos eram de entrega
            "busca": " ".join([c.get("nome", "")] + ([c.get("cpf", ""), so_digitos(c.get("cpf", ""))] if ve else [])
                              + [a.get("patrimonio", "") for a in ativos + acessorios]).lower(),
        })
    lista.sort(key=lambda t: t["pdf"].rsplit("_", 2)[-2:], reverse=True)
    return render_template("termos.html", pagina="termos", termos=lista, tipos_termo=gerador.TIPOS_TERMO, ve_dados=ve)


@app.post("/api/previa")
def previa_termo():
    """Pré-visualização: gera o mesmo PDF do /api/gerar numa pasta temporária e devolve direto ao navegador.
    Nada é salvo em saida/, nada vai para a D4Sign nem para o estoque."""
    payload = request.get_json(silent=True)
    erros, dados = validar(payload) if isinstance(payload, dict) else (["Dados inválidos."], None)
    if erros:
        g.auditado = True  # o corpo tem fotos: não vai inteiro para a auditoria automática
        return jsonify({"ok": False, "erros": erros}), 400
    col = dados["colaborador"]
    base = nome_arquivo(col["nome"], dados["tipo_termo"])
    try:
        with tempfile.TemporaryDirectory() as tmp:
            docx = gerador.preencher_docx(dados, os.path.join(tmp, base + ".docx"), gerador.hoje())
            with open(gerador.docx_para_pdf(docx, tmp), "rb") as f:
                conteudo = f.read()
    except Exception as e:
        app.logger.exception("Falha ao gerar a pré-visualização")
        _auditar_seguro("termo_previsualizado", resultado="falha", alvo=col.get("nome", ""), erro=str(e)[:300])
        return jsonify({"ok": False, "erros": [f"Não foi possível gerar a pré-visualização: {e}"]}), 500
    _auditar_seguro("termo_previsualizado", alvo=col.get("nome", ""), tipo_termo=dados["tipo_termo"])
    resp = app.response_class(conteudo, mimetype="application/pdf")
    resp.headers["Content-Disposition"] = f'inline; filename="PREVIA_{base}.pdf"'
    return resp


@app.post("/api/gerar")
def gerar():
    payload = request.get_json(silent=True)
    erros, dados = validar(payload) if isinstance(payload, dict) else (["Dados inválidos."], None)
    if erros:
        return jsonify({"ok": False, "erros": erros}), 400

    col = dados["colaborador"]  # o e-mail fica de fora: NÃO entra no documento
    email = payload["colaborador"]["email"].strip()
    base = nome_arquivo(col["nome"], dados["tipo_termo"])
    data_preenchimento = gerador.hoje()

    try:
        with tempfile.TemporaryDirectory() as tmp:
            docx = gerador.preencher_docx(dados, os.path.join(tmp, base + ".docx"), data_preenchimento)
            pdf_tmp = gerador.docx_para_pdf(docx, tmp)
            pdf = os.path.join(SAIDA, base + ".pdf")
            shutil.move(pdf_tmp, pdf)
    except Exception as e:  # mostra o motivo na tela (ex.: LibreOffice não encontrado)
        app.logger.exception("Falha ao gerar o PDF")
        _auditar_seguro("termo_gerado", resultado="falha", alvo=col.get("nome", ""), tipo_termo=dados["tipo_termo"],
                        erro=str(e)[:300])
        return jsonify({"ok": False, "erros": [f"Não foi possível gerar o PDF: {e}"]}), 500

    # Registro do envio (fica ao lado do PDF; é aqui que o e-mail é guardado)
    registro = {
        "gerado_em": datetime.now(gerador.FUSO).isoformat(timespec="seconds"),
        "gerado_por": g.usuario["email"],
        "data_preenchimento": data_preenchimento.isoformat(),
        "email_colaborador": email,
        "responsavel_empresa": d4sign.responsavel_valido(payload.get("responsavel_empresa")) or d4sign.email_empresa(),
        "dados": _sem_fotos(dados),
        "pdf": os.path.basename(pdf),
    }
    registro["d4sign"] = _enviar_d4sign(registro, pdf)
    with _trava_registros:
        _salvar_registro(os.path.join(SAIDA, base + ".json"), registro)
    _no_estoque(estoque.registrar_termo, base, dados, email, _posse_por_email(email), g.usuario["email"])
    _na_posse(base, dados, email, data_preenchimento, g.usuario["email"])  # depois do estoque (ele lê a posse de antes)
    _auditar_seguro("termo_gerado", alvo=col.get("nome", ""), termo=base, tipo_termo=dados["tipo_termo"],
                    colaborador=col.get("nome", ""),
                    itens=[" ".join(p for p in (i.get("tipo"), i.get("marca_modelo"), i.get("patrimonio")) if p)
                           for i in dados.get("ativos", []) + dados.get("acessorios", [])],
                    sha256_pdf=_sha256_arquivo(pdf), status=("enviado para assinatura" if registro["d4sign"].get("enviado")
                                                             else registro["d4sign"].get("erro") or "não enviado"))

    return jsonify({"ok": True, "pdf_url": f"/pdf/{os.path.basename(pdf)}", "d4sign": registro["d4sign"]})


def _sha256_arquivo(caminho):
    try:
        with open(caminho, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return ""


_reenviando = set()  # evita dois reenvios simultâneos do mesmo termo (clique duplo)


@app.post("/api/termos/<base>/reenviar")
def reenviar(base):
    """Tenta de novo o envio à D4Sign, continuando da etapa que falhou."""
    caminho = os.path.join(SAIDA, base + ".json")
    if "/" in base or "\\" in base or ".." in base or not os.path.exists(caminho):
        abort(404)
    with _trava_registros:
        if base in _reenviando:
            return jsonify({"ok": False, "erro": "Este termo já está sendo reenviado."}), 409
        _reenviando.add(base)
        registro = _ler_registro(caminho)
    try:
        atual = registro.get("d4sign", {})
        if atual.get("enviado"):
            return jsonify({"ok": True, "d4sign": atual})
        progresso = {k: atual[k] for k in ("uuid_documento", "etapas_ok") if k in atual}
        resultado = _enviar_d4sign(registro, os.path.join(SAIDA, registro["pdf"]), progresso)
        with _trava_registros:
            registro = _ler_registro(caminho)
            registro["d4sign"] = resultado
            _salvar_registro(caminho, registro)
    finally:
        with _trava_registros:
            _reenviando.discard(base)
    _auditar_seguro("termo_reenviado", resultado="sucesso" if resultado.get("enviado") else "falha", alvo=base,
                    termo=base, erro=resultado.get("erro", ""))
    return jsonify({"ok": bool(resultado.get("enviado")), "d4sign": resultado})


# type_post enviado pela D4Sign -> status do termo
EVENTOS_D4SIGN = {"1": "finalizado", "2": "email_nao_entregue", "3": "cancelado", "4": "assinado"}


def _ler_aviso_d4sign():
    """Normaliza o aviso da D4Sign (Webhook 1.0 ou 2.0, em form-data ou JSON).

    A documentação diz que o disparo é em form-data, mas mostra os exemplos 2.0 em
    JSON (com "signer"/"signers" aninhados); por isso aceitamos as duas formas.
    """
    dados = request.get_json(silent=True, force=True) if request.data[:1] in (b"{", b"[") else None
    if not isinstance(dados, dict):
        dados = request.form.to_dict()
        for campo in ("signer", "signers", "error_details"):  # aninhados enviados como texto JSON
            if isinstance(dados.get(campo), str):
                try:
                    dados[campo] = json.loads(dados[campo])
                except ValueError:
                    pass
        if "signer[email]" in dados:  # aninhados no estilo signer[email] / signers[0][email]
            dados["signer"] = {"email": dados["signer[email]"]}
        lista = [v for k, v in sorted(dados.items()) if re.fullmatch(r"signers\[\d+\]\[email\]", k)]
        if lista:
            dados["signers"] = [{"email": e} for e in lista]

    signer = dados.get("signer") if isinstance(dados.get("signer"), dict) else {}
    signers = [s for s in dados.get("signers") or [] if isinstance(s, dict)]
    erro = dados.get("error_details") if isinstance(dados.get("error_details"), dict) else {}
    return {
        "uuid": str(dados.get("uuid", "")), "type_post": str(dados.get("type_post", "")),
        "message": dados.get("message", ""), "event_datetime": dados.get("event_datetime", ""),
        "email": signer.get("email") or dados.get("email", ""),
        "assinaram": [s.get("email") for s in signers if s.get("email")],
        "motivo": erro.get("reason") or dados.get("cancellation_message", ""),
    }


def _momento_evento_d4sign(texto):
    """event_datetime da D4Sign (horário de Brasília) como datetime com fuso, ou None se não der para ler."""
    texto = str(texto or "").strip()
    for formato in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(texto[:19], formato).replace(tzinfo=gerador.FUSO)
        except ValueError:
            continue
    try:
        d = datetime.fromisoformat(texto)
        return d if d.tzinfo else d.replace(tzinfo=gerador.FUSO)
    except ValueError:
        return None


def _webhook_fora_do_prazo(aviso):
    """Motivo para recusar um aviso velho, do futuro (reenvio de uma chamada capturada) ou sem data legível, ou None."""
    quando = _momento_evento_d4sign(aviso["event_datetime"])
    if quando is None:  # sem a data não dá para conferir o prazo: recusa (antes era aceito sem conferir)
        return "event_datetime ausente ou ilegível; não dá para conferir o prazo"
    horas = float(os.environ.get("D4SIGN_WEBHOOK_TOLERANCIA_HORAS") or 24)
    agora = datetime.now(gerador.FUSO)
    if quando < agora - timedelta(hours=horas):
        return f"evento de {quando:%d/%m/%Y %H:%M}, mais antigo que {horas:g} h"
    if quando > agora + timedelta(minutes=10):
        return f"evento com data no futuro ({quando:%d/%m/%Y %H:%M})"
    return None


@app.post("/webhook/d4sign/<segredo>")
def webhook_d4sign(segredo):
    """Recebe os avisos da D4Sign.

    Desligado (404, como se não existisse) enquanto D4SIGN_WEBHOOK_SEGREDO ou D4SIGN_HMAC_SECRET estiverem vazios.
    Ligado, confere: o segredo da URL; o Content-Hmac (a D4Sign assina o UUID do documento com a Secret Key HMAC,
    não o corpo; veja d4sign.hmac_valido); o prazo do event_datetime (D4SIGN_WEBHOOK_TOLERANCIA_HORAS, padrão 24;
    sem data legível = 400); e ignora o mesmo evento repetido. O aviso "finalizado" (type_post 1) só é gravado
    depois de confirmar na API da D4Sign que o documento está mesmo finalizado: se a consulta falhar (503, a D4Sign
    pode reenviar) ou a situação divergir (409), nada muda e a recusa vai para a auditoria (webhook_recusado).
    O segredo da URL nunca vai para log nem auditoria (ROTAS_COM_SEGREDO).
    """
    esperado = os.environ.get("D4SIGN_WEBHOOK_SEGREDO", "")
    if not esperado or not os.environ.get("D4SIGN_HMAC_SECRET", "") or not hmac.compare_digest(segredo, esperado):
        abort(404)
    aviso = _ler_aviso_d4sign()
    doc, tipo, email = aviso["uuid"], aviso["type_post"], aviso["email"]
    if not d4sign.hmac_valido(doc, request.headers.get("Content-Hmac")):
        app.logger.warning("Webhook D4Sign com HMAC inválido (documento %s)", doc)
        _auditar_seguro("webhook_recusado", resultado="negado", por="d4sign", por_nome="D4Sign (webhook)",
                        documento=doc[:80])
        abort(401)
    motivo = _webhook_fora_do_prazo(aviso)
    if motivo:
        app.logger.warning("Webhook D4Sign fora do prazo (documento %s): %s", doc, motivo)
        _auditar_seguro("webhook_recusado", resultado="negado", por="d4sign", por_nome="D4Sign (webhook)",
                        documento=doc[:80], erro=motivo)
        abort(400)
    if tipo == "1":  # finalizado: confere na API antes de gravar (fora da trava; é uma chamada de rede)
        try:
            situacao = d4sign.status_documento(doc)
            motivo, codigo = None, 200
            if situacao["status_id"] != d4sign.STATUS_FINALIZADO:
                motivo = (f"aviso de finalizado, mas a D4Sign informa a situação {situacao['status_id']}"
                          f" ({situacao['status_nome'] or 'sem nome'})")
                codigo = 409
        except RuntimeError as e:
            motivo, codigo = f"não foi possível confirmar o finalizado na D4Sign: {e}", 503
        if motivo:
            app.logger.warning("Webhook D4Sign recusado (documento %s): %s", doc, motivo)
            _auditar_seguro("webhook_recusado", resultado="negado", por="d4sign", por_nome="D4Sign (webhook)",
                            documento=doc[:80], erro=motivo)
            return jsonify({"ok": False}), codigo
    with _trava_registros:
        for arq in os.listdir(SAIDA):
            if not arq.endswith(".json"):
                continue
            caminho = os.path.join(SAIDA, arq)
            try:
                registro = _ler_registro(caminho)
            except (OSError, ValueError):
                continue
            d = registro.get("d4sign", {})
            if not doc or d.get("uuid_documento") != doc:
                continue
            if any(ev.get("type_post") == tipo and ev.get("email") == email
                   and ev.get("event_datetime") == aviso["event_datetime"] for ev in d.get("eventos", [])):
                app.logger.warning("Webhook D4Sign repetido ignorado (documento %s)", doc)
                break  # mesmo evento de novo (reenvio da D4Sign ou chamada repetida): nada muda
            d.setdefault("eventos", []).append({
                "type_post": tipo, "email": email, "message": aviso["message"], "motivo": aviso["motivo"],
                "event_datetime": aviso["event_datetime"],
                "recebido_em": datetime.now(gerador.FUSO).isoformat(timespec="seconds"),
            })
            assinaram = d.setdefault("assinaram", [])
            novos = ([email] if tipo == "4" and email else []) + (aviso["assinaram"] if tipo == "1" else [])
            assinaram.extend(e for e in dict.fromkeys(novos) if e not in assinaram)
            if tipo == "4":
                if d.get("status") not in ("finalizado", "cancelado"):
                    d["status"] = "aguardando"
            elif tipo in EVENTOS_D4SIGN:
                d["status"] = EVENTOS_D4SIGN[tipo]
            registro["d4sign"] = d
            _salvar_registro(caminho, registro)
            _auditar_seguro("assinatura_atualizada", por="d4sign", por_nome="D4Sign (webhook)",
                            alvo=registro.get("dados", {}).get("colaborador", {}).get("nome", ""),
                            termo=os.path.splitext(arq)[0], status=d.get("status", ""),
                            evento={"1": "documento finalizado", "2": "e-mail não entregue", "3": "documento cancelado",
                                    "4": "assinatura de um signatário"}.get(tipo, tipo),
                            motivo=aviso["motivo"])
            break
        else:
            app.logger.warning("Webhook D4Sign para documento desconhecido: %s", doc)
    return jsonify({"ok": True})  # 200 sempre, para a D4Sign não ficar reenviando


# ---------------------------------------------------------------- comparativo entrega x devolução
RE_ID_COMPARATIVO = re.compile(r"^[A-Za-z0-9_]+$")


@app.template_filter("data_br")
def _filtro_data_br(valor):
    try:
        return gerador.data_br(valor) if valor else "—"
    except ValueError:
        return valor


def _pasta_comparativos():
    pasta = os.path.join(SAIDA, "comparativos")
    os.makedirs(pasta, exist_ok=True)
    return pasta


def _termos_salvos(tipo):
    """PDFs gerados por este sistema, de um tipo, para escolher sem precisar enviar o arquivo."""
    lista = []
    for arq in sorted(os.listdir(SAIDA), reverse=True):
        if not arq.endswith(".json"):
            continue
        try:
            r = _ler_registro(os.path.join(SAIDA, arq))
        except (OSError, ValueError):
            continue
        if (r.get("dados", {}).get("tipo_termo") or "entrega") != tipo or not r.get("pdf"):
            continue
        c = r.get("dados", {}).get("colaborador", {})
        try:
            quando = datetime.fromisoformat(r.get("gerado_em", "")).strftime("%d/%m/%Y %H:%M")
        except ValueError:
            quando = ""
        lista.append({"pdf": r["pdf"], "rotulo": f"{c.get('nome', '')} · CPF {_cpf_para_tela(c.get('cpf', ''))} · {quando}"})
    return lista


def _arquivo_termo(campo):
    """Conteúdo do PDF enviado (campo de arquivo) ou escolhido entre os termos gerados."""
    f = request.files.get(campo)
    if f and f.filename:
        return f.read(), f.filename
    salvo = request.form.get(campo + "_salvo", "")
    if salvo:
        if "/" in salvo or "\\" in salvo or not salvo.endswith(".pdf") or not os.path.exists(os.path.join(SAIDA, salvo)):
            raise comparativo.TermoInvalido("Termo escolhido não encontrado.")
        with open(os.path.join(SAIDA, salvo), "rb") as fh:
            return fh.read(), salvo
    nome = "entrega" if campo == "entrega" else "devolução"
    raise comparativo.TermoInvalido(f"Envie o PDF do termo de {nome} (ou escolha um dos termos gerados).")


@app.get("/comparar")
def pagina_comparar():
    anteriores = []
    pasta = _pasta_comparativos()
    for arq in sorted(os.listdir(pasta), reverse=True)[:30]:
        if arq.endswith(".json"):
            try:
                r = _ler_registro(os.path.join(pasta, arq))
            except (OSError, ValueError):
                continue
            anteriores.append({"id": arq[:-5], "nome": r["colaborador"]["nome"], "cpf": _cpf_para_tela(r["colaborador"]["cpf"]),
                               "resultado": r["resultado"], "situacao": _situacao_final(r),
                               "gerado_em": r.get("gerado_em_br", "")})
    return render_template("comparar.html", pagina="comparar", anteriores=anteriores,
                           salvos_entrega=_termos_salvos("entrega"), salvos_devolucao=_termos_salvos("devolucao"))


@app.post("/api/comparar")
def api_comparar():
    try:
        e_bytes, e_nome = _arquivo_termo("entrega")
        d_bytes, d_nome = _arquivo_termo("devolucao")
        relatorio = comparativo.comparar(comparativo.ler_termo(e_bytes, e_nome), comparativo.ler_termo(d_bytes, d_nome))
    except comparativo.TermoInvalido as e:
        _auditar_seguro("comparativo_gerado", resultado="falha", erro=str(e))
        return jsonify({"ok": False, "erro": str(e)}), 400
    agora = datetime.now(gerador.FUSO)
    relatorio["gerado_em"] = agora.isoformat(timespec="seconds")
    relatorio["gerado_em_br"] = agora.strftime("%d/%m/%Y %H:%M")
    id_ = f"{agora:%Y%m%d_%H%M%S}_{_slug(relatorio['colaborador']['nome'])}"
    with _trava_registros:
        _salvar_registro(os.path.join(_pasta_comparativos(), id_ + ".json"), relatorio)
    _auditar_seguro("comparativo_gerado", alvo=relatorio["colaborador"]["nome"], colaborador=relatorio["colaborador"]["nome"],
                    status=relatorio["resultado"], documento=id_)
    return jsonify({"ok": True, "id": id_, "url": f"/comparativos/{id_}", "resultado": relatorio["resultado"]})


def _caminho_comparativo(id_):
    caminho = os.path.join(_pasta_comparativos(), id_ + ".json")
    if not RE_ID_COMPARATIVO.match(id_) or not os.path.exists(caminho):
        abort(404)
    return caminho


def _situacao_final(r):
    """Liberado (automático), Liberado manualmente (decisão Sim com código) ou Pendente."""
    if r.get("resultado") == "Liberado":
        return "Liberado"
    ultima = (r.get("liberacoes") or [None])[-1]
    return "Liberado manualmente" if ultima and ultima.get("decisao") == "sim" else "Pendente"


@app.get("/comparativos/<id_>")
def ver_comparativo(id_):
    """Sem a permissão "ver termos e dados pessoais" a tela abre (a liberação continua), mas com o CPF mascarado."""
    r = _ler_registro(_caminho_comparativo(id_))
    if not g.usuario["ve_termos"]:
        r["colaborador"] = {**r.get("colaborador", {}), "cpf": mascarar_cpf(r.get("colaborador", {}).get("cpf", ""))}
        _auditar_seguro("acesso_negado", resultado="negado", tela="Comparativo", detalhe="CPF mascarado", alvo=id_)
    return render_template("comparativo.html", pagina="comparar", r=r, id_=id_, situacao=_situacao_final(r),
                           pode_liberar=liberacao.pode_liberar(g.usuario["email"]),
                           rotulo_status=comparativo.ROTULO_STATUS,
                           check_fisico=gerador.CHECK_FISICO, check_funcional=gerador.CHECK_FUNCIONAL)


@app.post("/api/comparativos/<id_>/liberacao")
def registrar_liberacao(id_):
    """Decisão Sim/Não registrada em nome de quem está logado (o login já confirmou a pessoa)."""
    corpo = request.get_json(silent=True) or {}
    decisao = corpo.get("decisao")
    justificativa = str(corpo.get("justificativa", "")).strip()[:1000]
    email, nome = g.usuario["email"], g.usuario["nome"]
    caminho = _caminho_comparativo(id_)
    try:
        if not liberacao.pode_liberar(email):
            raise liberacao.ErroLiberacao("Seu usuário não tem permissão para liberar comparativos.")
        if decisao not in ("sim", "nao"):
            raise liberacao.ErroLiberacao("Escolha se o comparativo será liberado (Sim ou Não).")
        if not justificativa:
            raise liberacao.ErroLiberacao("Descreva a análise feita (justificativa).")
        agora = datetime.now(gerador.FUSO)
        with _trava_registros:  # confere e grava juntos: duas decisões ao mesmo tempo não passam
            r = _ler_registro(caminho)
            if _situacao_final(r) != "Pendente":
                raise liberacao.ErroLiberacao("Este comparativo já está liberado.")
            r.setdefault("liberacoes", []).append({
                "decisao": decisao, "responsavel": nome, "email": email, "justificativa": justificativa,
                "em": agora.isoformat(timespec="seconds"), "em_br": agora.strftime("%d/%m/%Y %H:%M"),
                "confirmado_por": "login no sistema",
            })
            _salvar_registro(caminho, r)
    except liberacao.ErroLiberacao as e:
        _auditar_seguro("comparativo_liberacao", resultado="falha", alvo=id_, documento=id_, erro=str(e))
        return jsonify({"ok": False, "erro": str(e)}), 400
    app.logger.warning("Liberação manual de %s: %s por %s", id_, decisao, email)
    _auditar_seguro("comparativo_liberacao", alvo=r.get("colaborador", {}).get("nome", id_), documento=id_,
                    decisao="Sim (liberado)" if decisao == "sim" else "Não (continua pendente)", justificativa=justificativa)
    return jsonify({"ok": True, "situacao": _situacao_final(r)})


# ---------------------------------------------------------------- controle de ativos por colaborador
def _termos_por_email():
    """Termos gerados de cada e-mail (mais recente primeiro), para saber quem já tem termo e se está em dia."""
    por_email = {}
    for arq in os.listdir(SAIDA):
        if not arq.endswith(".json"):
            continue
        try:
            r = _ler_registro(os.path.join(SAIDA, arq))
        except (OSError, ValueError):
            continue
        email = (r.get("email_colaborador") or "").strip().lower()
        if not email:
            continue
        dados = r.get("dados", {})
        try:
            quando = datetime.fromisoformat(r.get("gerado_em", "")).strftime("%d/%m/%Y")
        except ValueError:
            quando = ""
        por_email.setdefault(email, []).append({
            "tipo": dados.get("tipo_termo") or "entrega", "gerado_em": r.get("gerado_em", ""), "gerado_em_br": quando,
            "pdf": r.get("pdf", ""), "url": f"/pdf/{r['pdf']}" if r.get("pdf") else "", "externo": False,
            "base": arq[:-5], "status": _status_assinatura(r.get("d4sign", {})),
            "itens": [{**i, "categoria": "ativo"} for i in dados.get("ativos", [])]
                     + [{**i, "categoria": "acessorio"} for i in dados.get("acessorios", [])],
        })
    for lista in por_email.values():
        lista.sort(key=lambda t: t["gerado_em"], reverse=True)
    return por_email


def _termos_colaborador(c, termos_email):
    """Termos gerados aqui + termos assinados fora do sistema e anexados (mais recente primeiro).
    O anexado vale como assinado e cobre os itens que estavam em posse quando foi anexado.
    Anexo ligado a um termo gerado (assinado fora da D4Sign) aparece junto dele: Termo 1 -> Assinatura 1."""
    gerados = {t["base"] for t in termos_email if t.get("base")}
    vinculadas = {}
    externos = []
    for t in c.get("termos_externos", []):
        if t.get("desconsiderado"):
            continue
        if t.get("termo") in gerados:
            vinculadas[t["termo"]] = t
            continue
        externos.append({
            "tipo": t["tipo"], "gerado_em": t["data"], "gerado_em_br": date.fromisoformat(t["data"]).strftime("%d/%m/%Y"),
            "pdf": "", "url": f"/api/inventario/{c['id']}/anexos/{t['id']}", "externo": True, "id": t["id"],
            "status": "Assinado", "obs": t.get("obs", ""), "nome_original": t.get("nome_original", ""),
            "anexado_por": t.get("por", ""), "anexado_em_br": _hora_br(t.get("anexado_em")),
            "itens": t.get("itens", []),
        })
    proprios = []
    for t in termos_email:
        a = vinculadas.get(t.get("base"))
        if a:  # assinado fora da D4Sign: vale como assinado e confere pelos itens do próprio termo
            t = {**t, "status": "Assinado", "status_d4sign": t["status"], "assinatura": {
                "id": a["id"], "url": f"/api/inventario/{c['id']}/anexos/{a['id']}",
                "nome_original": a.get("nome_original", ""), "data_br": date.fromisoformat(a["data"]).strftime("%d/%m/%Y"),
                "anexado_por": a.get("por", ""), "anexado_em_br": _hora_br(a.get("anexado_em")), "obs": a.get("obs", "")}}
        proprios.append(t)
    return sorted(proprios + externos, key=lambda t: t["gerado_em"], reverse=True)


def _cobertura(itens, termos):
    """Quais itens em posse estão cobertos por termo de entrega, somando todos os termos (não só o último).
    Cada item vale pelo(s) termo(s) de entrega que o trazem desde o último termo de devolução que o devolveu:
    quem devolveu só o computador e recebeu um notebook em termo à parte continua coberto pelos dois termos.
    Devolve (itens sem termo, termos que cobrem algum item em posse)."""
    cronologicos = sorted(termos, key=lambda t: t["gerado_em"])
    sem_termo, usados = [], []
    for i in itens:
        cobrem, qtd = [], 0
        for t in cronologicos:
            iguais = [x for x in t.get("itens", []) if inventario._mesmo_item(x, i)]
            if not iguais:
                continue
            if t["tipo"] == "devolucao":
                cobrem, qtd = [], 0
            else:
                cobrem.append(t)
                qtd += sum(int(x.get("quantidade") or 1) for x in iguais)
        if not cobrem or (i["categoria"] == "acessorio" and qtd < int(i.get("quantidade") or 1)):
            sem_termo.append(i)
        usados += [t for t in cobrem if t not in usados]
    return sem_termo, usados


def _pendencias(c, termos):
    """O que falta para o cadastro do colaborador ficar correto: 'pendente' (vermelho) ou 'atencao' (amarelo)."""
    situacao, itens = c.get("situacao", "normal"), c.get("itens", [])
    if situacao == "ignorado":
        return []
    lista = []
    if not itens and situacao not in inventario.SEM_ATIVOS:
        lista.append({"nivel": "pendente", "texto": "Ativos em posse não informados"})
    if itens:
        entrega = next((t for t in termos if t["tipo"] == "entrega"), None)
        if not entrega:
            lista.append({"nivel": "pendente", "texto": "Sem termo de entrega"})
        else:
            sem_termo, cobrem = _cobertura(itens, termos)
            if sem_termo:
                nomes = [inventario.descrever(i) for i in sem_termo]
                lista.append({"nivel": "atencao", "texto": "Sem termo de entrega para: " + ", ".join(nomes[:3])
                              + (f" e mais {len(nomes) - 3}" if len(nomes) > 3 else "")})
            for t in sorted(cobrem, key=lambda t: t["gerado_em"], reverse=True):
                if t["status"] != "Assinado":
                    lista.append({"nivel": "atencao", "texto": f"Termo de entrega de {t['gerado_em_br']}: {t['status'].lower()}"})
    return lista


def _vazio_inventario(id_, nome="", email=""):
    return {"id": id_, "nome": nome, "email": email, "situacao": "normal", "itens": [], "baixados": [],
            "trocas": [], "eventos": []}


def _linha_inventario(conta, c, termos):
    contagem = {}
    for i in c["itens"]:
        contagem[i["tipo"]] = contagem.get(i["tipo"], 0) + int(i.get("quantidade") or 1)
    n = inventario.nota_colaborador(c)
    termo = next((t for t in termos if t["tipo"] == "entrega"), None)
    return {**conta, "situacao": c.get("situacao", "normal"), "contagem": contagem,
            "total": sum(contagem.values()), "pendencias": _pendencias(c, termos), "nota": n["nota"],
            "faixa": n["faixa"], "classe": n["classe"], "trocas": len(c["trocas"]),
            "busca": " ".join(f"{i.get('patrimonio', '')} {i.get('marca_modelo', '')}" for i in c["itens"]),
            "termo": {"gerado_em_br": termo["gerado_em_br"], "status": termo["status"],
                      "externo": termo["externo"] or bool(termo.get("assinatura"))} if termo else None}


def _contas_m365(atualizar=False):
    try:
        return diretorio.listar_todos(atualizar), ""
    except diretorio.ErroDiretorio as e:
        app.logger.warning("Lista de colaboradores do M365 falhou: %s", e)
        return [], str(e)


MESES_CURTOS = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]


def _situacao_linha(l):
    """Mesma regra dos selos da tabela (controle.js): em_dia, atencao, pendente ou sem_ativos."""
    if any(p["nivel"] == "pendente" for p in l["pendencias"]):
        return "pendente"
    if l["pendencias"]:
        return "atencao"
    return "sem_ativos" if l["situacao"] in inventario.SEM_ATIVOS or not l["total"] else "em_dia"


def _tipo_pendencia(texto):
    """Agrupa os textos de pendência (que trazem datas e quantidades) em categorias fixas."""
    if texto.startswith("Ativos em posse"):
        return "Itens em posse não informados"
    if texto.startswith("Sem termo"):
        return "Sem termo de entrega"
    if "não confere" in texto:
        return "Termo desatualizado (itens mudaram)"
    return "Termo de entrega sem assinatura"


def _painel_apresentacao(validas, dados, termos, hoje):
    """Números extras do painel de apresentação (aba Painel)."""
    situacoes = {"em_dia": 0, "atencao": 0, "pendente": 0, "sem_ativos": 0}
    setores, pend, faixas = {}, {}, {}
    assinatura = {"Assinado": 0, "Aguardando": 0, "Não enviado/falhou": 0, "Sem termo": 0}
    for l in validas:
        s = _situacao_linha(l)
        situacoes[s] += 1
        for p in l["pendencias"]:
            k = _tipo_pendencia(p["texto"])
            pend[k] = pend.get(k, 0) + 1
        if l["total"]:
            setor = l.get("setor") or "Sem setor no M365"
            linha = setores.setdefault(setor, {"em_dia": 0, "atencao": 0, "pendente": 0})
            linha[s if s in linha else "pendente"] += 1
            st = (l["termo"] or {}).get("status")
            chave = ("Sem termo" if not st else "Assinado" if st == "Assinado"
                     else "Aguardando" if st == "Aguardando" else "Não enviado/falhou")
            assinatura[chave] += 1
            faixas[l["faixa"]] = faixas.get(l["faixa"], 0) + 1

    # Últimos 12 meses, do mais antigo ao atual
    meses = []
    a, m = hoje.year, hoje.month
    for _ in range(12):
        meses.append((a, m))
        a, m = (a - 1, 12) if m == 1 else (a, m - 1)
    meses.reverse()
    idx = {am: i for i, am in enumerate(meses)}
    rotulos = [f"{MESES_CURTOS[m - 1]}/{str(a)[2:]}" for a, m in meses]
    termos_mes = {"entrega": [0] * 12, "devolucao": [0] * 12}
    for lista in termos.values():
        for t in lista:
            try:
                d = datetime.fromisoformat(t["gerado_em"])
            except (KeyError, ValueError):
                continue
            i = idx.get((d.year, d.month))
            if i is not None:
                termos_mes["devolucao" if t["tipo"] == "devolucao" else "entrega"][i] += 1
    trocas_mes = {g: [0] * 12 for g, _ in inventario.GRUPOS_MOTIVO}
    for c in dados["colaboradores"].values():
        for t in c["trocas"]:
            d = inventario._data_troca(t)
            i = idx.get((d.year, d.month))
            g = inventario.MOTIVOS.get(t.get("motivo"), {}).get("grupo")
            if i is not None and g in trocas_mes:
                trocas_mes[g][i] += 1

    base = len(validas) - situacoes["sem_ativos"]
    return {
        "situacoes": situacoes,
        "pct_em_dia": round(situacoes["em_dia"] / base * 100) if base else None,
        "assinatura": list(assinatura.items()),
        "pendencias": sorted(pend.items(), key=lambda kv: -kv[1]),
        "faixas": [(r, faixas.get(r, 0), cl) for _, r, cl in inventario.FAIXAS],
        "setores": sorted(([k, v] for k, v in setores.items()), key=lambda kv: -sum(kv[1].values()))[:10],
        "meses": rotulos, "termos_mes": termos_mes, "trocas_mes": trocas_mes,
        "grupos": inventario.GRUPOS_MOTIVO,
        "atualizado": datetime.now(gerador.FUSO).strftime("%d/%m/%Y %H:%M"),
    }


def _painel(linhas, dados, termos=None):
    """Números do dashboard da tela Controle de ativos."""
    hoje = gerador.hoje()
    validas = [l for l in linhas if l["situacao"] != "ignorado"]
    por_tipo, por_setor, modelos, idade = {}, {}, {}, {"Até 1 ano": 0, "1 a 3 anos": 0, "3 a 5 anos": 0,
                                                       "Mais de 5 anos": 0, "Sem data": 0}
    for c in dados["colaboradores"].values():
        if c.get("situacao") == "ignorado":
            continue
        for i in c["itens"]:
            q = int(i.get("quantidade") or 1)
            por_tipo[i["tipo"]] = por_tipo.get(i["tipo"], 0) + q
            if i["categoria"] == "ativo":
                if i.get("marca_modelo"):
                    m = f"{i['tipo']} · {i['marca_modelo']}"
                    modelos[m] = modelos.get(m, 0) + 1
                try:
                    anos = (hoje - date.fromisoformat(i.get("desde", ""))).days / 365.25
                    faixa = "Até 1 ano" if anos < 1 else "1 a 3 anos" if anos < 3 else "3 a 5 anos" if anos < 5 else "Mais de 5 anos"
                except ValueError:
                    faixa = "Sem data"
                idade[faixa] += 1
    for l in validas:
        if l["total"]:
            setor = l.get("setor") or "Sem setor no M365"
            por_setor[setor] = por_setor.get(setor, 0) + l["total"]
    motivos, tipos_troca, culpa = {}, {}, 0
    limite = hoje - timedelta(days=365)
    for c in dados["colaboradores"].values():
        for t in c["trocas"]:
            if inventario._data_troca(t) < limite:
                continue
            m = inventario.MOTIVOS.get(t["motivo"], {})
            motivos[t["motivo"]] = motivos.get(t["motivo"], 0) + 1
            tipos_troca[t["tipo"]] = tipos_troca.get(t["tipo"], 0) + 1
            culpa += m.get("grupo") == "colaborador"
    ordenar = lambda d: sorted(d.items(), key=lambda kv: -kv[1])
    com_trocas = [l for l in validas if l["trocas"]]
    return {
        "apresentacao": _painel_apresentacao(validas, dados, termos or {}, hoje),
        "kpis": {
            "colaboradores": len(validas),
            "com_itens": sum(1 for l in validas if l["total"]),
            "pendentes": sum(1 for l in validas if any(p["nivel"] == "pendente" for p in l["pendencias"])),
            "atencao": sum(1 for l in validas if l["pendencias"] and all(p["nivel"] == "atencao" for p in l["pendencias"])),
            "sem_termo": sum(1 for l in validas if l["total"] and not l["termo"]),
            "itens": sum(por_tipo.values()),
            "ativos": sum(q for t, q in por_tipo.items() if t in gerador.TIPOS_ATIVO),
            "trocas_12m": sum(motivos.values()), "culpa_12m": culpa,
            "nota_media": round(sum(l["nota"] for l in com_trocas) / len(com_trocas), 1) if com_trocas else None,
        },
        "por_tipo": ordenar(por_tipo), "por_setor": ordenar(por_setor)[:10], "modelos": ordenar(modelos)[:8],
        "idade": list(idade.items()),
        "motivos": [(inventario.MOTIVOS[k]["rotulo"], n, inventario.MOTIVOS[k]["grupo"]) for k, n in ordenar(motivos)],
        "tipos_troca": ordenar(tipos_troca),
        "menores_notas": [{"id": l["id"], "nome": l["nome"], "nota": l["nota"], "classe": l["classe"], "trocas": l["trocas"]}
                          for l in sorted(com_trocas, key=lambda l: (l["nota"], -l["trocas"]))[:6]],
    }


@app.get("/controle-ativos")
def controle_ativos():
    return render_template("controle.html", pagina="controle", tipos_ativo=TIPOS_ATIVO, acessorios=ACESSORIOS,
                           estados=ESTADOS, motivos=inventario.MOTIVOS, grupos_motivo=inventario.GRUPOS_MOTIVO,
                           baixas=inventario.BAIXAS, situacoes=inventario.SITUACOES, faixas=inventario.FAIXAS,
                           peso_reincidencia=inventario.PESO_REINCIDENCIA, upgrades=inventario.UPGRADES,
                           motivos_upgrade=inventario.MOTIVOS_UPGRADE, grupos_upgrade=inventario.GRUPOS_UPGRADE,
                           ram_capacidades=inventario.RAM_CAPACIDADES, ram_tipos=inventario.RAM_TIPOS,
                           ssd_capacidades=inventario.SSD_CAPACIDADES, ssd_interfaces=inventario.SSD_INTERFACES,
                           gpu_memorias=inventario.GPU_MEMORIAS, computadores=inventario.COMPUTADORES,
                           tipos_termo=inventario.TIPOS_TERMO, marcas_componente=inventario.marcas_componente(),
                           bonus=inventario.BONUS, tipos_pilha=inventario.TIPOS_PILHA,
                           max_pilhas=inventario.MAX_PILHAS, usam_pilha=inventario.USAM_PILHA,
                           tipos_cadastro=inventario.TIPOS_CADASTRO, destinos_retorno=estoque.DESTINOS_RETORNO)


@app.get("/api/inventario")
def api_inventario():
    """Todos os colaboradores do M365 + quem só existe no inventário (ex.: já desligado com ativo em posse)."""
    contas, erro_m365 = _contas_m365(request.args.get("atualizar") == "1")
    dados, termos = inventario.ler(), _termos_por_email()
    linhas, vistos = [], set()
    for conta in contas:
        vistos.add(conta["id"])
        c = dados["colaboradores"].get(conta["id"]) or _vazio_inventario(conta["id"])
        linhas.append(_linha_inventario({**conta, "fora_m365": False}, c,
                                        _termos_colaborador(c, termos.get(conta["email"].lower(), []))))
    for id_, c in dados["colaboradores"].items():
        if id_ in vistos or (not c["itens"] and c.get("situacao") == "ignorado"):
            continue
        conta = {"id": id_, "nome": c.get("nome", ""), "email": c.get("email", ""), "setor": "", "cargo": "",
                 "fora_m365": not erro_m365}
        linhas.append(_linha_inventario(conta, c, _termos_colaborador(c, termos.get(conta["email"].lower(), []))))
    return jsonify({"ok": True, "colaboradores": linhas, "painel": _painel(linhas, dados, termos),"erro_m365": erro_m365,
                    "catalogo": inventario.catalogo(_modelos_dos_termos())})


def _modelos_dos_termos():
    """(tipo, modelo) já usados nos termos gerados: completam o catálogo de modelos (principalmente acessórios)."""
    pares = []
    for arq in os.listdir(SAIDA):
        if arq.endswith(".json"):
            try:
                d = _ler_registro(os.path.join(SAIDA, arq)).get("dados", {})
            except (OSError, ValueError):
                continue
            pares += [(x.get("tipo"), x.get("marca_modelo")) for x in d.get("ativos", []) + d.get("acessorios", [])]
    return pares


def _conta(id_):
    """Nome, e-mail e setor do colaborador: do M365 (cache) ou do que já está guardado no inventário."""
    if not diretorio.RE_ID.match(id_ or ""):
        abort(404)
    contas, _ = _contas_m365()
    conta = next((c for c in contas if c["id"] == id_), None)
    if conta:
        return {**conta, "fora_m365": False}
    c = inventario.ler()["colaboradores"].get(id_)
    if not c:
        abort(404)
    return {"id": id_, "nome": c.get("nome", ""), "email": c.get("email", ""), "setor": "", "cargo": "",
            "fora_m365": bool(contas)}


def _hora_br(iso):
    try:
        return datetime.fromisoformat(iso).strftime("%d/%m/%Y %H:%M")
    except (TypeError, ValueError):
        return ""


@app.get("/api/inventario/<id_>")
def api_inventario_colaborador(id_):
    conta = _conta(id_)
    c = inventario.ler()["colaboradores"].get(id_) or _vazio_inventario(id_)
    termos = _termos_colaborador(c, _termos_por_email().get(conta["email"].lower(), []))
    trocas = []
    for t in sorted(c["trocas"], key=lambda t: (t.get("data", ""), t.get("registrado_em", "")), reverse=True):
        m = inventario.MOTIVOS.get(t["motivo"], {})
        trocas.append({**t, "motivo_rotulo": m.get("rotulo", t["motivo"]), "grupo": m.get("grupo", ""),
                       "peso": m.get("peso", 0), "antigo_txt": inventario.descrever(t["antigo"]),
                       "novo_txt": inventario.descrever(t["novo"])})
    upgrades = []
    for u in sorted(c.get("upgrades", []), key=lambda u: (u.get("data", ""), u.get("registrado_em", "")), reverse=True):
        m = inventario.MOTIVOS_UPGRADE.get(u["motivo"], {})
        upgrades.append({**u, "motivo_rotulo": m.get("rotulo", u["motivo"]), "grupo": m.get("grupo", ""),
                         "rotulo": inventario.UPGRADES.get(u["upgrade"], {}).get("rotulo", u["upgrade"]),
                         "origem_txt": inventario.descrever(u.get("origem", {})), "texto": inventario.texto_upgrade(u)})
    bonus = [{**b, "rotulo": inventario.BONUS.get(b["motivo"], {}).get("rotulo", b["motivo"]),
              "pontos": inventario.BONUS.get(b["motivo"], {}).get("pontos", 0)}
             for b in sorted(c.get("bonus", []), key=lambda b: (b.get("data", ""), b.get("registrado_em", "")), reverse=True)]
    pilhas = [{**p, "rotulo": inventario.TIPOS_PILHA.get(p["tipo"], p["tipo"])}
              for p in sorted(c.get("pilhas", []), key=lambda p: (p.get("data", ""), p.get("registrado_em", "")), reverse=True)]
    rotulo_baixa = {"troca": "Trocado", "upgrade": "Substituído em upgrade", **inventario.BAIXAS}
    baixados = [{**i, "nome": inventario.nome_item(i), "baixa_em_br": _hora_br(i["baixa"]["em"]),
                 "baixa_rotulo": rotulo_baixa.get(i["baixa"]["motivo"], "")}
                for i in reversed(c["baixados"])]
    desconsiderados = [{"tipo": t["tipo"], "nome_original": t.get("nome_original", ""),
                        "url": f"/api/inventario/{id_}/anexos/{t['id']}", "em_br": _hora_br(t["desconsiderado"]["em"]),
                        "por": t["desconsiderado"]["por"], "motivo": t["desconsiderado"]["motivo"],
                        "termo": t.get("termo", "")}
                       for t in c.get("termos_externos", []) if t.get("desconsiderado")]
    app.logger.warning("Inventário do colaborador %s consultado por %s", id_, g.usuario["email"])  # LGPD: quem viu
    return jsonify({
        "ok": True, "colaborador": {**conta, "situacao": c.get("situacao", "normal"), "situacao_obs": c.get("situacao_obs", "")},
        "itens": [{**i, "nome": inventario.nome_item(i), "registrado_em_br": _hora_br(i.get("registrado_em"))}
                  for i in c["itens"]],
        "baixados": baixados, "trocas": trocas, "upgrades": upgrades, "bonus": bonus, "pilhas": pilhas,
        "eventos": [{**e, "em_br": _hora_br(e["em"])} for e in reversed(c["eventos"])],
        "nota": inventario.nota_colaborador(c), "pendencias": _pendencias(c, termos),
        "termos": [{k: v for k, v in t.items() if k != "itens"} for t in termos],
        "termos_desconsiderados": desconsiderados,
    })


def _resposta_inventario(acao):
    """Executa a alteração e devolve JSON; erros de validação viram 400 com a mensagem."""
    try:
        acao()
    except inventario.ErroInventario as e:
        return jsonify({"ok": False, "erro": str(e)}), 400
    return jsonify({"ok": True})


def _corpo():
    corpo = request.get_json(silent=True)
    return corpo if isinstance(corpo, dict) else {}


@app.get("/api/inventario/modelos")
def inventario_modelos():
    """Modelos cadastrados na tela + catálogo completo (para as listas de Marca/Modelo)."""
    return jsonify({"ok": True, "modelos": inventario.modelos_cadastrados(),
                    "catalogo": inventario.catalogo(_modelos_dos_termos())})


@app.post("/api/inventario/modelos")
def inventario_cadastrar_modelo():
    b, por = _corpo(), g.usuario["email"]
    try:
        novo = inventario.cadastrar_modelo(b.get("tipo"), b.get("modelo"), por)
    except inventario.ErroInventario as e:
        return jsonify({"ok": False, "erro": str(e)}), 400
    app.logger.warning("Inventário: modelo cadastrado (%s: %s) por %s", novo["tipo"], novo["modelo"], por)
    return jsonify({"ok": True, "modelo": novo})


@app.post("/api/inventario/modelos/<modelo_id>/remover")
def inventario_remover_modelo(modelo_id):
    app.logger.warning("Inventário: modelo %s removido da lista por %s", modelo_id, g.usuario["email"])
    return _resposta_inventario(lambda: inventario.remover_modelo(modelo_id, g.usuario["email"]))


@app.post("/api/inventario/<id_>/itens")
def inventario_incluir(id_):
    conta, por, b = _conta(id_), g.usuario["email"], _corpo()
    app.logger.warning("Inventário: inclusão para %s por %s", id_, por)

    def acao():
        item = inventario.incluir(id_, conta["nome"], conta["email"], b, por)
        if b.get("usar_estoque") is not False:  # item que a pessoa já tinha antes do estoque existir não sai dele
            _no_estoque(estoque.entrega_posse, item, conta["email"], conta["nome"], por)
    return _resposta_inventario(acao)


@app.post("/api/inventario/<id_>/itens/<item_id>")
def inventario_editar(id_, item_id):
    conta, por = _conta(id_), g.usuario["email"]
    app.logger.warning("Inventário: correção do item %s de %s por %s", item_id, id_, por)

    def acao():
        antes = _item_em_posse(id_, item_id)
        depois = inventario.editar(id_, item_id, _corpo(), por)
        if antes:
            _no_estoque(estoque.item_editado, antes, depois, item_id, conta["email"], conta["nome"], por)
    return _resposta_inventario(acao)


@app.post("/api/inventario/<id_>/itens/<item_id>/troca")
def inventario_trocar(id_, item_id):
    conta, b, por = _conta(id_), _corpo(), g.usuario["email"]
    app.logger.warning("Inventário: troca do item %s de %s por %s", item_id, id_, por)

    def acao():
        antigo = _item_em_posse(id_, item_id)
        novo = inventario.trocar(id_, item_id, b.get("motivo"), str(b.get("descricao") or ""),
                                 str(b.get("data") or ""), b.get("novo"), por)
        _no_estoque(estoque.entrega_posse, novo, conta["email"], conta["nome"], por)
        if antigo:
            _no_estoque(estoque.retorno_posse, antigo, b.get("destino_antigo"), conta["email"], conta["nome"], por,
                        f"Saiu em troca. {str(b.get('descricao') or '')[:300]}")
    return _resposta_inventario(acao)


@app.post("/api/inventario/<id_>/itens/<item_id>/baixa")
def inventario_baixar(id_, item_id):
    conta, b, por = _conta(id_), _corpo(), g.usuario["email"]
    app.logger.warning("Inventário: baixa do item %s de %s por %s", item_id, id_, por)

    def acao():
        item, obs = _item_em_posse(id_, item_id), str(b.get("obs") or "")
        inventario.baixar(id_, item_id, b.get("motivo"), obs, por, conservado=b.get("conservado") is True)
        if b.get("motivo") == "engano":
            _no_estoque(estoque.estornar_item, item_id, por, "Item lançado por engano")
        elif item:
            _no_estoque(estoque.retorno_posse, item, b.get("destino"), conta["email"], conta["nome"], por, obs[:300])
    return _resposta_inventario(acao)


@app.post("/api/inventario/<id_>/bonus")
def inventario_bonus(id_):
    conta, b = _conta(id_), _corpo()
    app.logger.warning("Inventário: ponto positivo para %s por %s", id_, g.usuario["email"])
    return _resposta_inventario(lambda: inventario.registrar_bonus(id_, conta["nome"], conta["email"], b.get("motivo"),
                                                                   str(b.get("data") or ""), str(b.get("descricao") or ""),
                                                                   g.usuario["email"]))


@app.post("/api/inventario/<id_>/bonus/<bonus_id>/cancelar")
def inventario_cancelar_bonus(id_, bonus_id):
    _conta(id_)
    b = _corpo()
    app.logger.warning("Inventário: ponto positivo %s de %s cancelado por %s", bonus_id, id_, g.usuario["email"])
    return _resposta_inventario(lambda: inventario.cancelar_bonus(id_, bonus_id, str(b.get("motivo") or ""),
                                                                  g.usuario["email"]))


@app.post("/api/inventario/<id_>/pilhas")
def inventario_pilhas(id_):
    conta = _conta(id_)
    app.logger.warning("Inventário: troca de pilhas para %s por %s", id_, g.usuario["email"])
    return _resposta_inventario(lambda: inventario.registrar_pilhas(id_, conta["nome"], conta["email"], _corpo(),
                                                                    g.usuario["email"]))


@app.post("/api/inventario/<id_>/pilhas/<pilha_id>/cancelar")
def inventario_cancelar_pilhas(id_, pilha_id):
    _conta(id_)
    b = _corpo()
    app.logger.warning("Inventário: troca de pilhas %s de %s cancelada por %s", pilha_id, id_, g.usuario["email"])
    return _resposta_inventario(lambda: inventario.cancelar_pilhas(id_, pilha_id, str(b.get("motivo") or ""),
                                                                   g.usuario["email"]))


@app.post("/api/inventario/<id_>/itens/<item_id>/upgrade")
def inventario_upgrade(id_, item_id):
    conta, por = _conta(id_), g.usuario["email"]
    app.logger.warning("Inventário: upgrade a partir do item %s de %s por %s", item_id, id_, por)

    def acao():
        reg = inventario.upgrade(id_, item_id, _corpo(), por)
        novo = _item_em_posse(id_, reg["novo_id"]) if reg.get("novo_id") else None
        if novo:
            _no_estoque(estoque.entrega_posse, novo, conta["email"], conta["nome"], por)
    return _resposta_inventario(acao)


@app.post("/api/inventario/<id_>/termos")
def inventario_anexar_termo(id_):
    """Termo assinado fora do sistema (PDF ou foto): passa a contar como termo assinado."""
    conta = _conta(id_)
    f = request.files.get("arquivo")
    if not f or not f.filename:
        return jsonify({"ok": False, "erro": "Escolha o arquivo do termo assinado."}), 400
    tipo, termo = request.form.get("tipo"), None
    base = (request.form.get("termo") or "").strip()
    if base:  # assinatura de um termo gerado aqui, feita fora da D4Sign
        termo, erro = _termo_para_assinatura(base, conta["email"])
        if erro:
            return jsonify({"ok": False, "erro": erro}), 400
        tipo = termo.pop("tipo")
    app.logger.warning("Inventário: termo externo anexado para %s por %s%s", id_, g.usuario["email"],
                       f" (assinatura do termo {base})" if base else "")
    return _resposta_inventario(lambda: inventario.anexar_termo(
        id_, conta["nome"], conta["email"], tipo, request.form.get("data", ""),
        request.form.get("obs", ""), f.filename, f.read(inventario.MAX_BYTES_ANEXO + 1), g.usuario["email"], termo))


def _termo_para_assinatura(base, email):
    """Termo gerado que vai receber a assinatura feita fora da D4Sign: ({base, tipo, gerado_em, itens}, "") ou (None, erro)."""
    caminho = os.path.join(SAIDA, base + ".json")
    if not RE_BASE_TERMO.fullmatch(base) or not os.path.isfile(caminho):
        return None, "Termo não encontrado."
    try:
        r = _ler_registro(caminho)
    except (OSError, ValueError):
        return None, "Não foi possível ler o termo."
    if (r.get("email_colaborador") or "").strip().lower() != (email or "").strip().lower():
        return None, "Este termo não é deste colaborador."
    if _status_assinatura(r.get("d4sign", {})) == "Assinado":
        return None, "Este termo já foi assinado pela D4Sign."
    try:
        gerado_em = datetime.fromisoformat(r.get("gerado_em", "")).date().isoformat()
    except ValueError:
        gerado_em = "2000-01-01"
    dados = r.get("dados", {})
    itens = [{**i, "categoria": "ativo"} for i in dados.get("ativos", [])] + \
            [{**i, "categoria": "acessorio"} for i in dados.get("acessorios", [])]
    return {"base": base, "tipo": dados.get("tipo_termo") or "entrega", "gerado_em": gerado_em, "itens": itens}, ""


@app.get("/api/inventario/<id_>/anexos/<anexo_id>")
def inventario_ver_anexo(id_, anexo_id):
    _exigir_dados_pessoais("Termo anexado")
    _conta(id_)
    try:
        pasta, arquivo, mimetype, nome = inventario.arquivo_anexo(id_, anexo_id)
    except inventario.ErroInventario:
        abort(404)
    app.logger.warning("Inventário: termo anexado %s de %s aberto por %s", anexo_id, id_, g.usuario["email"])
    return send_from_directory(pasta, arquivo, mimetype=mimetype, download_name=nome,
                               as_attachment=request.args.get("download") == "1")


@app.post("/api/inventario/<id_>/anexos/<anexo_id>/desconsiderar")
def inventario_desconsiderar_anexo(id_, anexo_id):
    _conta(id_)
    b = _corpo()
    app.logger.warning("Inventário: termo anexado %s de %s desconsiderado por %s", anexo_id, id_, g.usuario["email"])
    return _resposta_inventario(lambda: inventario.desconsiderar_termo(id_, anexo_id, str(b.get("motivo") or ""),
                                                                       g.usuario["email"]))


@app.post("/api/inventario/<id_>/situacao")
def inventario_situacao(id_):
    conta, b = _conta(id_), _corpo()
    return _resposta_inventario(lambda: inventario.definir_situacao(id_, conta["nome"], conta["email"], b.get("situacao"),
                                                                    str(b.get("obs") or ""), g.usuario["email"]))


@app.get("/api/inventario/<id_>/termo")
def inventario_termo(id_):
    """Dados para abrir o formulário de termo já preenchido com o que o colaborador tem em posse."""
    conta = _conta(id_)
    c = inventario.ler()["colaboradores"].get(id_) or _vazio_inventario(id_)
    try:
        colaborador = diretorio.colaborador(id_) if not conta["fora_m365"] else None
    except (ValueError, diretorio.ErroDiretorio) as e:
        app.logger.warning("Termo pelo inventário: dados do M365 indisponíveis para %s: %s", id_, e)
        colaborador = None
    colaborador = _ocultar_contato(colaborador, "Termo pelo Controle de ativos") or {"nome": conta["nome"], "email": conta["email"]}
    app.logger.warning("Termo pelo inventário de %s aberto por %s", id_, g.usuario["email"])
    campos = ("tipo", "descricao", "marca_modelo", "patrimonio", "estado", "quantidade", "obs")

    def para_termo(i):
        """A configuração após upgrades (RAM, SSD, placa de vídeo) vai na observação do item no termo."""
        d = {k: i.get(k, "") for k in campos}
        config = "; ".join(f"{inventario.UPGRADES[k]['rotulo']}: {v}" for k, v in i.get("config", {}).items()
                           if k in inventario.UPGRADES)
        d["obs"] = " · ".join(p for p in (d["obs"], config) if p)[:200]
        return d
    return jsonify({"ok": True, "colaborador": colaborador,
                    "ativos": [para_termo(i) for i in c["itens"] if i["categoria"] == "ativo"],
                    "acessorios": [para_termo(i) for i in c["itens"] if i["categoria"] == "acessorio"]})


def _nomes_csv():
    contas, _ = _contas_m365()
    return {c["id"]: (c["nome"], c["email"], c["setor"]) for c in contas}


def _baixar_csv(texto, nome):
    resp = app.response_class(texto, mimetype="text/csv")
    resp.headers["Content-Disposition"] = f'attachment; filename="{nome}_{datetime.now(gerador.FUSO):%Y%m%d_%H%M}.csv"'
    return resp


@app.get("/inventario/exportar.csv")
def inventario_exportar():
    _exigir_dados_pessoais("Exportação do inventário (CSV)")
    app.logger.warning("Inventário exportado por %s", g.usuario["email"])
    if request.args.get("o") == "trocas":
        return _baixar_csv(inventario.exportar_trocas_csv(_nomes_csv()), "historico_trocas")
    if request.args.get("o") == "upgrades":
        return _baixar_csv(inventario.exportar_upgrades_csv(_nomes_csv()), "historico_upgrades")
    if request.args.get("o") == "pilhas":
        return _baixar_csv(inventario.exportar_pilhas_csv(_nomes_csv()), "historico_pilhas")
    return _baixar_csv(inventario.exportar_csv(_nomes_csv()), "ativos_por_colaborador")


@app.get("/inventario/modelo.csv")
def inventario_modelo():
    return _baixar_csv(inventario.modelo_csv(), "modelo_importacao_ativos")


@app.post("/api/inventario/importar")
def inventario_importar():
    """Planilha CSV: primeiro confere (confirmar=0) e mostra linha a linha; depois grava (confirmar=1)."""
    f = request.files.get("arquivo")
    if not f or not f.filename:
        return jsonify({"ok": False, "erro": "Escolha a planilha (.csv)."}), 400
    if not f.filename.lower().endswith((".csv", ".txt")):
        return jsonify({"ok": False, "erro": "Envie a planilha em CSV (no Excel: Arquivo → Salvar como → CSV)."}), 400
    contas, erro_m365 = _contas_m365()
    if erro_m365:
        return jsonify({"ok": False, "erro": f"Sem a lista do Microsoft 365 não dá para importar: {erro_m365}"}), 502
    confirmar = request.form.get("confirmar") == "1"
    try:
        linhas = inventario.ler_planilha(f.read(5 * 1024 * 1024))
        resultado = inventario.importar(linhas, {c["email"].lower(): (c["id"], c["nome"]) for c in contas if c["email"]},
                                        g.usuario["email"], confirmar)
    except inventario.ErroInventario as e:
        return jsonify({"ok": False, "erro": str(e)}), 400
    if confirmar:
        app.logger.warning("Inventário: importação de %d linha(s) por %s",
                           sum(r["status"] != "erro" for r in resultado), g.usuario["email"])
    return jsonify({"ok": True, "confirmado": confirmar, "linhas": resultado})


# ---------------------------------------------------------------- estoque: apoio ao Controle e aos termos
def _no_estoque(funcao, *args):
    """O estoque acompanha a operação principal: se ele falhar, o termo ou a posse continuam valendo."""
    try:
        return funcao(*args)
    except Exception:
        app.logger.exception("Falha ao atualizar o estoque (%s)", funcao.__name__)
        return None


def _item_em_posse(id_, item_id):
    c = inventario.ler()["colaboradores"].get(id_) or {}
    return next((dict(i) for i in c.get("itens", []) if i["id"] == item_id), None)


def _posse_por_email(email):
    alvo = (email or "").strip().lower()
    return [i for c in inventario.ler()["colaboradores"].values() if (c.get("email") or "").lower() == alvo for i in c["itens"]]


def _id_por_email(email):
    """Id do colaborador (M365) pelo e-mail: lista do M365 (cache) ou registro que já existe no inventário."""
    alvo = (email or "").strip().lower()
    contas, _ = _contas_m365()
    conta = next((c for c in contas if (c.get("email") or "").lower() == alvo), None)
    if conta:
        return conta["id"], conta.get("nome", "")
    for id_, c in inventario.ler()["colaboradores"].items():
        if (c.get("email") or "").lower() == alvo:
            return id_, c.get("nome", "")
    return None, ""


def _na_posse(base, dados, email, data_termo, por):
    """Leva os itens do termo para a posse do colaborador no Controle de ativos. Se falhar, o termo continua valendo."""
    try:
        id_, nome = _id_por_email(email)
        if not id_:
            app.logger.warning("Termo %s: e-mail sem colaborador no M365/inventário; posse não atualizada", base)
            return None
        res = inventario.registrar_termo(id_, dados["colaborador"].get("nome") or nome, email, dados["tipo_termo"],
                                         list(dados.get("ativos") or []) + list(dados.get("acessorios") or []),
                                         data_termo, base, por)
        app.logger.warning("Termo %s -> posse de %s: %s", base, id_, res)
        return res
    except Exception:
        app.logger.exception("Falha ao atualizar a posse pelo termo %s", base)
        return None


# ---------------------------------------------------------------- estoque: telas
@app.get("/estoque")
def pagina_estoque():
    return render_template("estoque.html", pagina="estoque", tipos_ativo=TIPOS_ATIVO, acessorios=ACESSORIOS,
                           mov_manuais=estoque.MOV_MANUAIS, motivos_descarte=estoque.MOTIVOS_DESCARTE,
                           destinos_descarte=estoque.DESTINOS_DESCARTE, sanitizacao=estoque.SANITIZACAO,
                           catalogo=inventario.catalogo(_modelos_dos_termos()))


@app.get("/api/estoque")
def api_estoque():
    return jsonify({"ok": True, **estoque.visao()})


@app.post("/api/estoque/linhas")
def estoque_criar():
    return _resposta_inventario(lambda: estoque.criar(_corpo(), g.usuario["email"]))


@app.post("/api/estoque/linhas/<linha_id>")
def estoque_editar(linha_id):
    return _resposta_inventario(lambda: estoque.editar(linha_id, _corpo(), g.usuario["email"]))


@app.post("/api/estoque/linhas/<linha_id>/movimento")
def estoque_movimentar(linha_id):
    return _resposta_inventario(lambda: estoque.movimentar(linha_id, _corpo(), g.usuario["email"]))


@app.post("/api/estoque/linhas/<linha_id>/arquivo")
def estoque_arquivar(linha_id):
    return _resposta_inventario(lambda: estoque.arquivar(linha_id, _corpo().get("ativo") is True, g.usuario["email"]))


def _auditar_descarte(x):
    f = x["final"]
    _auditar("ativo_descartado", item=" ".join(p for p in (estoque.nome_linha(x), x.get("patrimonio")) if p),
             destino=estoque.DESTINOS_DESCARTE[f["destino"]], local=f["local"], data=f["data"], documento=f["documento"])


@app.post("/api/estoque/descartes")
def estoque_descartar():
    def acao():
        x = estoque.registrar_descarte(_corpo(), g.usuario["email"])
        if x["status"] == "descartado":
            _auditar_descarte(x)
    return _resposta_inventario(acao)


@app.post("/api/estoque/descartes/<descarte_id>/concluir")
def estoque_concluir_descarte(descarte_id):
    return _resposta_inventario(lambda: _auditar_descarte(estoque.concluir_descarte(descarte_id, _corpo(), g.usuario["email"])))


@app.post("/api/estoque/descartes/<descarte_id>/cancelar")
def estoque_cancelar_descarte(descarte_id):
    def acao():
        motivo = str(_corpo().get("motivo") or "")
        x = estoque.cancelar_descarte(descarte_id, motivo, g.usuario["email"])
        _auditar("descarte_cancelado", item=estoque.nome_linha(x), motivo=motivo.strip()[:300])
    return _resposta_inventario(acao)


@app.get("/estoque/exportar.csv")
def estoque_exportar():
    _exigir_dados_pessoais("Exportação do estoque (CSV)")  # movimentos e descartes trazem nomes de colaboradores
    o = request.args.get("o")
    return _baixar_csv(estoque.exportar_csv(o), {"movimentos": "estoque_movimentos", "descartes": "estoque_descartes"}.get(o, "estoque_saldo"))


# ---------------------------------------------------------------- exclusão de termo e auditoria
RE_BASE_TERMO = re.compile(r"Termo_[^/\\.]+")
MIN_MOTIVO_EXCLUSAO = 10


def _caminho_termo(base):
    caminho = os.path.join(SAIDA, base + ".json")
    if not RE_BASE_TERMO.fullmatch(base) or not os.path.isfile(caminho):
        abort(404)
    return caminho


def _termos_assinados_fora():
    """Bases dos termos gerados aqui que têm assinatura (feita fora da D4Sign) anexada no Controle de ativos."""
    return {t["termo"] for c in inventario.ler()["colaboradores"].values() for t in c.get("termos_externos", [])
            if t.get("termo") and not t.get("desconsiderado")}


def _bloqueio_exclusao(registro, base, assinados_fora=None):
    """Motivo que impede excluir o termo, ou "". Documento assinado ou em assinatura é prova: não some daqui."""
    d = registro.get("d4sign") or {}
    if d.get("status") == "finalizado":
        return "Termo já assinado: não pode ser excluído."
    if d.get("enviado") and d.get("status") != "cancelado":
        return "Termo em assinatura na D4Sign: cancele o documento lá antes de excluir."
    if base in (_termos_assinados_fora() if assinados_fora is None else assinados_fora):
        return ("Termo com assinatura anexada no Controle de ativos: não pode ser excluído. "
                "Desconsidere a assinatura lá antes, se ela estiver errada.")
    if base in _reenviando:
        return "Este termo está sendo reenviado. Aguarde."
    return ""


def _resumo_termo(registro, base):
    """Fotografia do termo guardada no log (CPF mascarado), com o hash do PDF apagado."""
    dados, pdf = registro.get("dados", {}), os.path.basename(registro.get("pdf", ""))
    col, d4 = dados.get("colaborador", {}), registro.get("d4sign") or {}
    sha, tamanho = "", 0
    try:
        with open(os.path.join(SAIDA, pdf), "rb") as f:
            conteudo = f.read()
        sha, tamanho = hashlib.sha256(conteudo).hexdigest(), len(conteudo)
    except OSError:
        sha = "PDF não encontrado"
    itens = [{k: i.get(k, "") for k in ("tipo", "marca_modelo", "patrimonio", "estado")} | {"quantidade": i.get("quantidade", 1)}
             for i in dados.get("ativos", []) + dados.get("acessorios", [])]
    return {"base": base, "pdf": pdf, "sha256_pdf": sha, "tamanho_pdf": tamanho,
            "tipo_termo": dados.get("tipo_termo") or "entrega", "colaborador": col.get("nome", ""),
            "cpf_mascarado": mascarar_cpf(col.get("cpf", "")) if len(so_digitos(col.get("cpf", ""))) == 11 else "",
            "email": registro.get("email_colaborador", ""), "gerado_em": registro.get("gerado_em", ""),
            "gerado_por": registro.get("gerado_por", ""), "data_preenchimento": registro.get("data_preenchimento", ""),
            "itens": itens, "d4sign": {k: d4.get(k) for k in ("modo", "enviado", "status", "uuid_documento") if k in d4}}


def _motivo_exclusao(b):
    motivo = str(b.get("motivo") or "").strip()[:500]
    return motivo if len(motivo) >= MIN_MOTIVO_EXCLUSAO else ""


ERRO_MOTIVO_EXCLUSAO = f"Descreva o motivo da exclusão (pelo menos {MIN_MOTIVO_EXCLUSAO} caracteres)."


def _resumo_item_estoque(l):
    grupo = f"{l['grupo']}: " if l.get("grupo") else ""
    saldo = l.get("saldo_texto") or l["saldo"]
    return f"{grupo}{l['nome']} (saldo {saldo}, em uso {l.get('em_uso', 0)}, ideal {l.get('ideal', 0)})"


@app.post("/api/estoque/linhas/<linha_id>/excluir/codigo")
def excluir_item_estoque_codigo(linha_id):
    """1ª etapa: confere se pode excluir e manda o código para o e-mail de quem está logado."""
    motivo = _motivo_exclusao(_corpo())
    if not motivo:
        return jsonify({"ok": False, "erro": ERRO_MOTIVO_EXCLUSAO}), 400
    try:
        item = _resumo_item_estoque(estoque.para_excluir(linha_id))
        destino = acesso.enviar_codigo(f"excluir_estoque:{linha_id}", g.usuario["email"],
                                       f"Item: {item}\nMotivo informado: {motivo}\n\n"
                                       "ATENÇÃO: depois de confirmada, esta exclusão NÃO poderá ser desfeita.")
    except (estoque.ErroEstoque, acesso.ErroAcesso) as e:
        return jsonify({"ok": False, "erro": str(e)}), 400
    _auditar("exclusao_item_solicitada", item=item, motivo=motivo)
    return jsonify({"ok": True, "destino": destino, "validade_min": acesso.VALIDADE_SEG // 60})


@app.post("/api/estoque/linhas/<linha_id>/excluir")
def excluir_item_estoque(linha_id):
    """2ª etapa: com o código certo, registra no log e só então tira o item do cadastro."""
    b, por = _corpo(), g.usuario["email"]
    motivo = _motivo_exclusao(b)
    if not motivo:
        return jsonify({"ok": False, "erro": ERRO_MOTIVO_EXCLUSAO}), 400
    if b.get("ciente") is not True:
        return jsonify({"ok": False, "erro": "Confirme que você sabe que a exclusão não pode ser desfeita."}), 400
    try:
        item = _resumo_item_estoque(estoque.para_excluir(linha_id))
    except estoque.ErroEstoque as e:
        return jsonify({"ok": False, "erro": str(e)}), 400
    try:
        acesso.conferir_codigo(f"excluir_estoque:{linha_id}", por, str(b.get("codigo") or ""))
    except acesso.ErroAcesso as e:
        _auditar("exclusao_item_codigo_invalido", resultado="negado", alvo=item, item=item, motivo=motivo, erro=str(e))
        return jsonify({"ok": False, "erro": str(e)}), 400
    try:
        _auditar("item_estoque_excluido", item=item, motivo=motivo)
    except OSError:  # sem o log, nada é apagado
        app.logger.exception("Falha ao gravar o log de auditoria")
        return jsonify({"ok": False, "erro": "Não foi possível gravar o log de auditoria. Nada foi excluído."}), 500
    return _resposta_inventario(lambda: estoque.excluir(linha_id, motivo, por))


@app.post("/api/termos/<base>/excluir/codigo")
def excluir_termo_codigo(base):
    """1ª etapa: confere se pode excluir e manda o código para o e-mail de quem está logado."""
    caminho, b = _caminho_termo(base), _corpo()
    motivo = _motivo_exclusao(b)
    if not motivo:
        return jsonify({"ok": False, "erro": ERRO_MOTIVO_EXCLUSAO}), 400
    with _trava_registros:
        registro = _ler_registro(caminho)
    bloqueio = _bloqueio_exclusao(registro, base)
    if bloqueio:
        _auditar("exclusao_bloqueada", resultado="negado", alvo=base, termo=base, motivo=motivo, erro=bloqueio)
        return jsonify({"ok": False, "erro": bloqueio}), 409
    r = _resumo_termo(registro, base)
    detalhe = (f"Termo: {r['tipo_termo']} de {r['colaborador']}, gerado em {r['gerado_em'][:10]}.\nMotivo informado: {motivo}\n\n"
               "ATENÇÃO: depois de confirmada, esta exclusão NÃO poderá ser desfeita.")
    try:
        destino = acesso.enviar_codigo(f"excluir_termo:{base}", g.usuario["email"], detalhe)
    except acesso.ErroAcesso as e:
        return jsonify({"ok": False, "erro": str(e)}), 400
    _auditar("exclusao_solicitada", termo=base, motivo=motivo)
    return jsonify({"ok": True, "destino": destino, "validade_min": acesso.VALIDADE_SEG // 60})


@app.post("/api/termos/<base>/excluir")
def excluir_termo(base):
    """2ª etapa: com o código certo, registra no log e só então apaga o PDF e o registro do termo."""
    caminho, b, por = _caminho_termo(base), _corpo(), g.usuario["email"]
    motivo = _motivo_exclusao(b)
    if not motivo:
        return jsonify({"ok": False, "erro": ERRO_MOTIVO_EXCLUSAO}), 400
    if b.get("ciente") is not True:
        return jsonify({"ok": False, "erro": "Confirme que você sabe que a exclusão não pode ser desfeita."}), 400
    try:
        acesso.conferir_codigo(f"excluir_termo:{base}", por, str(b.get("codigo") or ""))
    except acesso.ErroAcesso as e:
        _auditar("exclusao_codigo_invalido", resultado="negado", alvo=base, termo=base, motivo=motivo, erro=str(e))
        return jsonify({"ok": False, "erro": str(e)}), 400
    with _trava_registros:
        if not os.path.isfile(caminho):
            return jsonify({"ok": False, "erro": "Este termo já foi excluído."}), 404
        registro = _ler_registro(caminho)
        bloqueio = _bloqueio_exclusao(registro, base)
        if bloqueio:
            _auditar("exclusao_bloqueada", resultado="negado", alvo=base, termo=base, motivo=motivo, erro=bloqueio)
            return jsonify({"ok": False, "erro": bloqueio}), 409
        try:
            _auditar("termo_excluido", motivo=motivo, termo=_resumo_termo(registro, base))
        except OSError:  # sem o log, nada é apagado
            app.logger.exception("Falha ao gravar o log de auditoria")
            return jsonify({"ok": False, "erro": "Não foi possível gravar o log de auditoria. Nada foi excluído."}), 500
        try:
            try:
                os.remove(os.path.join(SAIDA, os.path.basename(registro.get("pdf", ""))))
            except FileNotFoundError:
                pass
            os.remove(caminho)  # por último: se o PDF falhar, o termo continua na lista
        except OSError as e:
            app.logger.exception("Falha ao apagar o termo %s", base)
            _auditar("exclusao_falhou", resultado="falha", alvo=base, termo=base, motivo=motivo, erro=str(e))
            return jsonify({"ok": False, "erro": "Não foi possível apagar os arquivos do termo. Tente de novo."}), 500
    app.logger.warning("Termo %s excluído por %s", base, por)
    mantidos = _no_estoque(estoque.estornar_termo, base, por, "Termo excluído") or []
    try:
        inventario.estornar_termo(base, por)
    except Exception:
        app.logger.exception("Falha ao desfazer na posse o termo %s", base)
    return jsonify({"ok": True, "estoque_mantido": mantidos})


# ---------------------------------------------------------------- tela de auditoria (governança)
def _filtros_auditoria():
    a = request.args
    return {"de": a.get("de") or None, "ate": a.get("ate") or None, "categoria_": a.get("categoria") or None,
            "usuario": a.get("usuario") or None, "resultado": a.get("resultado") or None,
            "criticidade_": a.get("criticidade") or None, "acao": a.get("acao") or None, "texto": a.get("q") or None}


def _verificar_auditoria(forcar=False):
    """Confere a integridade; se quebrou, registra o alerta (uma vez por estado do arquivo) e avisa por e-mail."""
    v = auditoria.verificar(usar_cache=not forcar)
    if not v["ok"] and _alerta_integridade.get("quebra") != (v["quebra_em"], v["total"]):
        _alerta_integridade["quebra"] = (v["quebra_em"], v["total"])
        _auditar_seguro("auditoria_integridade_falhou", resultado="falha", erro=v["motivo"], registro=v["quebra_em"])
        auditoria.alertar_quebra(v)
    return v


_alerta_integridade = {}


def _integridade_tela(v):
    selo = v.get("ultimo_selo") or {}
    return {**v, "ultimo_em_br": _hora_br(v.get("ultimo_em")), "primeiro_em_br": _hora_br(v.get("primeiro_em")),
            "verificado_em_br": _hora_br(v.get("verificado_em")), "ultimo_selo_br": _hora_br(selo.get("em")),
            "ultimo_selo_seq": selo.get("seq"), "selo_por_email": bool(auditoria.emails_selo()),
            "tamanho_mb": round(v.get("tamanho_bytes", 0) / 1024 / 1024, 2)}


@app.get("/auditoria")
def pagina_auditoria():
    _exigir_leitor_auditoria()
    v = _verificar_auditoria()
    _auditar_seguro("auditoria_consultada")
    return render_template("auditoria.html", pagina="auditoria", integridade=_integridade_tela(v),
                           categorias=auditoria.CATEGORIAS, criticidades=auditoria.CRITICIDADES,
                           resultados=auditoria.RESULTADOS, retencao_anos=auditoria.RETENCAO_ANOS,
                           restrita=bool(_leitores_auditoria()))


@app.get("/api/auditoria")
def api_auditoria():
    _exigir_leitor_auditoria()
    try:
        pagina, por_pagina = int(request.args.get("pagina") or 1), int(request.args.get("por_pagina") or 50)
    except ValueError:
        pagina, por_pagina = 1, 50
    r = auditoria.consultar(**_filtros_auditoria(), pagina=pagina, por_pagina=por_pagina)
    r.pop("_todos")
    for x in r["registros"]:
        x["em_br"] = _hora_br(x.get("em"))
        x["em_br_seg"] = (datetime.fromisoformat(x["em"]).strftime("%d/%m/%Y %H:%M:%S") if x.get("em") else "")
        x["categoria_rotulo"] = auditoria.CATEGORIAS.get(x["categoria"], x["categoria"])
    return jsonify({"ok": True, **r, "integridade": _integridade_tela(_verificar_auditoria())})


@app.post("/api/auditoria/verificar")
def api_auditoria_verificar():
    _exigir_leitor_auditoria()
    v = _verificar_auditoria(forcar=True)
    _auditar_seguro("auditoria_verificada", resultado="sucesso" if v["ok"] else "falha",
                    status=f"{v['total']} registro(s), {'íntegro' if v['ok'] else 'QUEBRADO no nº ' + str(v['quebra_em'])}")
    return jsonify({"ok": True, "integridade": _integridade_tela(auditoria.verificar())})


@app.post("/api/auditoria/selar")
def api_auditoria_selar():
    _exigir_leitor_auditoria()
    v = _verificar_auditoria(forcar=True)
    if not v["ok"]:
        return jsonify({"ok": False, "erro": "A auditoria está com a integridade quebrada: não é possível selar. "
                                             "Acione o time de tecnologia."}), 409
    selo, novo = auditoria.selar("manual", g.usuario["email"])
    if not selo:
        return jsonify({"ok": False, "erro": "Ainda não há registros para selar."}), 400
    if novo:
        _auditar_seguro("auditoria_selada", selo=f"nº {selo['n']} até o registro {selo['seq']}")
    return jsonify({"ok": True, "novo": novo, "selo": selo, "integridade": _integridade_tela(auditoria.verificar())})


@app.get("/auditoria/exportar.csv")
def auditoria_exportar():
    _exigir_leitor_auditoria()
    filtros = _filtros_auditoria()
    todos = auditoria.consultar(**filtros, por_pagina=10)["_todos"]
    app.logger.warning("Log de auditoria exportado por %s", g.usuario["email"])
    _auditar_seguro("auditoria_exportada", linhas=len(todos),
                    filtros={k: v for k, v in request.args.items() if v})
    return _baixar_csv(inventario._csv([auditoria.linha_csv(r) for r in todos], auditoria.CABECALHO_CSV), "auditoria")


@app.get("/auditoria/evidencias.zip")
def auditoria_pacote():
    _exigir_leitor_auditoria()
    conteudo, v = auditoria.pacote_evidencias(g.usuario["email"])
    _auditar_seguro("auditoria_pacote", status=f"{v['total']} registro(s), {'íntegro' if v['ok'] else 'QUEBRADO'}")
    nome = f"auditoria_evidencias_{datetime.now(gerador.FUSO):%Y%m%d_%H%M}.zip"
    return app.response_class(conteudo, mimetype="application/zip",
                              headers={"Content-Disposition": f'attachment; filename="{nome}"'})


@app.get("/pdf/<path:nome>")
def baixar_pdf(nome):
    """PDF do termo (CPF, RG, endereço). A abertura fica na auditoria (termo_pdf_aberto, AUDITORIA_POR_ROTA)."""
    _exigir_dados_pessoais("PDF de termo")  # antes do 404: quem não pode ver não descobre se o arquivo existe
    if not nome.endswith(".pdf") or "/" in nome or "\\" in nome:
        abort(404)
    return send_from_directory(SAIDA, nome, mimetype="application/pdf",
                               as_attachment=request.args.get("download") == "1")


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["registrar-webhook"]:  # uma vez, depois de publicar o site
        try:
            print("Webhook 2.0 do cofre:", d4sign.registrar_webhook_cofre())
        except RuntimeError as e:
            sys.exit(f"Não foi possível registrar o webhook: {e}")
        sys.exit(0)
    try:  # auditoria: marca a subida do sistema e liga o selo diário de integridade
        auditoria.registrar("sistema_iniciado", "sistema", "Sistema", "", "", "", {"status": "servidor iniciado"})

        def _registrar_selo(selo, novo, v):
            if not v["ok"]:
                auditoria.registrar("auditoria_integridade_falhou", "sistema", "Sistema", "", "", "",
                                    {"erro": v["motivo"], "registro": v["quebra_em"]}, resultado="falha")
            if novo:
                auditoria.registrar("auditoria_selada", "sistema", "Sistema", "", "", "",
                                    {"selo": f"nº {selo['n']} até o registro {selo['seq']} (diário)"})
        auditoria.iniciar_selo_diario(_registrar_selo)
    except Exception as e:
        print(f"[AUDITORIA] Não foi possível iniciar a auditoria: {e}", flush=True)
    host, port = os.environ.get("HOST", "127.0.0.1"), int(os.environ.get("PORT", "5000"))
    try:  # servidor de produção (Windows, Linux e macOS)
        from waitress import serve
        print(f"Site no ar em http://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{port}")
        # X-Forwarded-For/Proto/Host só valem vindos do Caddy (TRUSTED_PROXY); de qualquer outro, são descartados
        serve(app, host=host, port=port, threads=8, **configuracao.opcoes_waitress())
    except ImportError:
        app.run(host=host, port=port)
