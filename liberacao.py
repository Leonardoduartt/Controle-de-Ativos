"""Liberação manual de comparativos Pendentes e envio de e-mail pelo Microsoft Graph.

A liberação é registrada em nome de quem está logado (o login já confirma a pessoa com senha e
código por e-mail), desde que o e-mail dela esteja em RESPONSAVEIS.

E-mail pelo Microsoft Graph, com um aplicativo do Entra ID sem usuário logado (client credentials):
variáveis GRAPH_* e EMAIL_REMETENTE no .env. Usado pelos códigos do login (acesso.py). Para testar sem
enviar, use EMAIL_SIMULADO=true: o código aparece só no console do servidor. Nunca ative a simulação no
site publicado.
"""

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

# Ponto de partida de quem pode liberar comparativos pendentes. Depois vale a marcação "Pode liberar
# comparativos" de cada usuário na tela Usuários (acesso.py). Ter acesso ao site não basta.
RESPONSAVEIS = {
    "ana.silva@empresa.com.br",
    "carlos.lima@empresa.com.br",
    "bruno.costa@empresa.com.br",
    "diego.santos@empresa.com.br",
}

# Única caixa autorizada a enviar os códigos (no Exchange, o aplicativo também é restrito a ela)
REMETENTE_PERMITIDO = "suporte@empresa.com.br"

_trava = threading.Lock()


class ErroLiberacao(Exception):
    pass


def pode_liberar(email):
    import acesso  # aqui dentro: acesso.py importa este módulo
    return acesso.pode_liberar(email)


def mascarar(email):
    usuario, dominio = email.split("@", 1)
    return f"{usuario[:2]}***@{dominio}"


def _simulado():
    return os.environ.get("EMAIL_SIMULADO", "").lower() == "true"


_token = {"valor": "", "expira": 0.0}  # token do Graph, reaproveitado até perto de vencer


def _graph_config():
    cfg = {k: os.environ.get(k, "").strip() for k in
           ("GRAPH_TENANT_ID", "GRAPH_CLIENT_ID", "GRAPH_CLIENT_SECRET", "EMAIL_REMETENTE")}
    faltando = [k for k, v in cfg.items() if not v]
    if faltando:
        raise ErroLiberacao(f"O envio de e-mail não está configurado ({', '.join(faltando)} no .env). "
                            "Fale com o administrador.")
    return cfg


def _chamar(req, acao="recusou o envio"):
    """Abre a requisição e devolve (status, corpo JSON ou {}); erros viram ErroLiberacao legível."""
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            corpo = r.read()
            return r.status, json.loads(corpo) if corpo else {}
    except urllib.error.HTTPError as e:
        try:
            detalhe = json.loads(e.read() or b"{}")
            erro = detalhe.get("error")
            msg = (erro.get("message") if isinstance(erro, dict) else detalhe.get("error_description") or erro) or ""
        except ValueError:
            msg = ""
        raise ErroLiberacao(f"Microsoft {acao} (HTTP {e.code}). {msg}".strip()) from e
    except OSError as e:
        raise ErroLiberacao(f"Não foi possível falar com a Microsoft: {e}") from e


def _token_graph(cfg):
    with _trava:
        if _token["valor"] and time.time() < _token["expira"] - 120:
            return _token["valor"]
    url = f"https://login.microsoftonline.com/{urllib.parse.quote(cfg['GRAPH_TENANT_ID'])}/oauth2/v2.0/token"
    dados = urllib.parse.urlencode({
        "client_id": cfg["GRAPH_CLIENT_ID"], "client_secret": cfg["GRAPH_CLIENT_SECRET"],
        "scope": "https://graph.microsoft.com/.default", "grant_type": "client_credentials",
    }).encode()
    _, r = _chamar(urllib.request.Request(url, data=dados, method="POST"),
                   "recusou o login do aplicativo (confira GRAPH_TENANT_ID, GRAPH_CLIENT_ID e GRAPH_CLIENT_SECRET)")
    with _trava:
        _token.update(valor=r["access_token"], expira=time.time() + int(r.get("expires_in", 3600)))
    return r["access_token"]


def enviar_email(para, assunto, texto):
    if _simulado():
        print(f"[EMAIL SIMULADO] Para: {para} | {assunto}\n{texto}", flush=True)
        return
    cfg = _graph_config()
    remetente = cfg["EMAIL_REMETENTE"].lower()
    if remetente != REMETENTE_PERMITIDO:
        raise ErroLiberacao(f"Remetente não autorizado ({remetente}). Os códigos só podem sair de {REMETENTE_PERMITIDO}.")
    url = f"https://graph.microsoft.com/v1.0/users/{urllib.parse.quote(remetente, safe='@')}/sendMail"
    corpo = json.dumps({
        "message": {"subject": assunto, "body": {"contentType": "Text", "content": texto},
                    "toRecipients": [{"emailAddress": {"address": para}}]},
        "saveToSentItems": True,  # fica na pasta Itens Enviados do suporte@ (auditoria)
    }).encode()
    req = urllib.request.Request(url, data=corpo, method="POST", headers={
        "Authorization": f"Bearer {_token_graph(cfg)}", "Content-Type": "application/json"})
    _chamar(req)  # 202 Accepted quando a Microsoft aceita o envio
