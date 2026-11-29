"""Integração com a D4Sign (V2).

Na V1 este módulo roda em modo SIMULAÇÃO: monta exatamente o que seria enviado
(documento + lista de signatários) e devolve um resumo, sem chamar a API.

Para ativar na V2:
  1. Preencha no arquivo .env: D4SIGN_TOKEN_API, D4SIGN_SAFE_UUID (UUID do cofre)
     e, se a sua conta usar, D4SIGN_CRYPT_KEY.
  2. Teste primeiro no sandbox (D4SIGN_BASE_URL=https://sandbox.d4sign.com.br/api/v1).
  3. Mude D4SIGN_ENABLED=true.

Fluxo da API (documentação oficial: https://docapi.d4sign.com.br/):
  a) POST /documents/{uuid_cofre}/upload           -> envia o PDF, devolve uuid do documento
  b) POST /documents/{uuid_documento}/createlist   -> cadastra os signatários
  c) POST /documents/{uuid_documento}/sendtosigner -> dispara os e-mails de assinatura

Webhook 2.0: cadastrado UMA vez para o cofre inteiro (POST /webhooks/v2/), com
`python app.py registrar-webhook`. Assim não gasta requisição a mais por termo.
Cada aviso traz o cabeçalho Content-Hmac = "sha256=" + HMAC-SHA256(uuid do documento).

Cada etapa concluída fica registrada em "etapas_ok". Se uma etapa falhar (ex.: limite
de 10 requisições/hora), o reenvio continua de onde parou, sem duplicar o documento.
"""

import hashlib
import hmac
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid


class ErroEnvio(RuntimeError):
    """Falha no envio, levando junto o que já foi feito para permitir o reenvio."""

    def __init__(self, mensagem, progresso):
        super().__init__(mensagem)
        self.progresso = progresso


RESPONSAVEIS_PADRAO = "marcos@empresa.com.br,paula@empresa.com.br"


def responsaveis_empresa():
    """Quem pode assinar pela Empresa (testemunha), na ordem do .env; o primeiro é o padrão do formulário.

    Lido a cada uso (e não na importação) para respeitar o .env carregado pelo app.
    Cada termo vai para UM só deles, escolhido no formulário.
    """
    bruto = os.environ.get("D4SIGN_RESPONSAVEIS_EMPRESA", RESPONSAVEIS_PADRAO)
    lista = []
    for e in bruto.split(","):
        e = e.strip().lower()
        if e and e not in lista:
            lista.append(e)
    return lista or RESPONSAVEIS_PADRAO.split(",")


def email_empresa():
    """Responsável padrão da Empresa (o primeiro da lista)."""
    return responsaveis_empresa()[0]


def responsavel_valido(email):
    """Devolve o e-mail normalizado se ele estiver na lista de responsáveis; senão None."""
    email = (email or "").strip().lower()
    return email if email in responsaveis_empresa() else None


def nome_responsavel(email):
    """'marcos@empresa.com.br' -> 'Marcos' (rótulo do formulário)."""
    return (email or "").split("@")[0].replace(".", " ").title()


def _cfg():
    return {
        "enabled": os.environ.get("D4SIGN_ENABLED", "false").lower() == "true",
        "base_url": os.environ.get("D4SIGN_BASE_URL", "https://sandbox.d4sign.com.br/api/v1").rstrip("/"),
        "token": os.environ.get("D4SIGN_TOKEN_API", ""),
        "crypt": os.environ.get("D4SIGN_CRYPT_KEY", ""),  # só se estiver habilitado na conta
        "cofre": os.environ.get("D4SIGN_SAFE_UUID", ""),
        "pasta": os.environ.get("D4SIGN_FOLDER_UUID", ""),
        # act: 1 = Assinar, 2 = Aprovar, 3 = Reconhecer, 4 = Assinar como parte,
        #      5 = Assinar como testemunha ... (confirme a tabela com o suporte D4Sign)
        "act_colaborador": os.environ.get("D4SIGN_ACT_COLABORADOR", "1"),
        "act_empresa": os.environ.get("D4SIGN_ACT_EMPRESA", "1"),
    }


def webhook_url():
    """URL pública que recebe os avisos da D4Sign, ou None se não estiver configurada."""
    site = os.environ.get("SITE_URL_PUBLICA", "").rstrip("/")
    segredo = os.environ.get("D4SIGN_WEBHOOK_SEGREDO", "")
    return f"{site}/webhook/d4sign/{segredo}" if site and segredo else None


def hmac_valido(uuid_documento, cabecalho):
    """Confere o Content-Hmac do webhook. Sem D4SIGN_HMAC_SECRET configurado, recusa todos os avisos."""
    chave = os.environ.get("D4SIGN_HMAC_SECRET", "")
    if not chave:
        return False
    esperado = "sha256=" + hmac.new(chave.encode(), (uuid_documento or "").encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperado, (cabecalho or "").strip().lower())


def registrar_webhook_cofre():
    """Cadastra (ou atualiza) o Webhook 2.0 do cofre apontando para este site."""
    cfg, url = _cfg(), webhook_url()
    if not (cfg["token"] and cfg["cofre"]):
        raise RuntimeError("Preencha D4SIGN_TOKEN_API e D4SIGN_SAFE_UUID no .env.")
    if not url:
        raise RuntimeError("Preencha SITE_URL_PUBLICA e D4SIGN_WEBHOOK_SEGREDO no .env.")
    return _post_json(_url(cfg, "/webhooks/v2/"), {"type": "cofre", "uuid": cfg["cofre"], "url": url})


def signatarios(email_colaborador, email_responsavel=None):
    """Destinatários do termo: o colaborador e UM responsável da Empresa (Marcos ou Paula, nunca os dois)."""
    cfg = _cfg()
    return [
        {"email": email_colaborador, "act": cfg["act_colaborador"], "foreign": "0",
         "certificadoicpbr": "0", "assinatura_presencial": "0"},
        {"email": responsavel_valido(email_responsavel) or email_empresa(), "act": cfg["act_empresa"], "foreign": "0",
         "certificadoicpbr": "0", "assinatura_presencial": "0"},
    ]


def _url(cfg, caminho):
    params = {"tokenAPI": cfg["token"]}
    if cfg["crypt"]:
        params["cryptKey"] = cfg["crypt"]
    return f"{cfg['base_url']}{caminho}?{urllib.parse.urlencode(params)}"


def _abrir(req, timeout):
    """Executa a requisição e transforma erros HTTP em mensagens legíveis."""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise RuntimeError("Limite de envios por hora da D4Sign atingido; tente reenviar mais tarde.") from None
        corpo = e.read().decode(errors="replace")
        try:
            detalhe = json.loads(corpo).get("message") or corpo
        except (ValueError, AttributeError):
            detalhe = corpo or e.reason
        raise RuntimeError(f"D4Sign respondeu {e.code}: {detalhe}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"Não foi possível conectar à D4Sign: {e.reason}") from None


def _post_json(url, corpo):
    req = urllib.request.Request(
        url, data=json.dumps(corpo).encode(), method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    return _abrir(req, 60)


def _post_arquivo(url, caminho_pdf, campos_extras=None):
    fronteira = uuid.uuid4().hex
    with open(caminho_pdf, "rb") as f:
        conteudo = f.read()
    nome = os.path.basename(caminho_pdf)
    corpo = b"".join(
        f"--{fronteira}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
        for k, v in (campos_extras or {}).items()
    )
    corpo += (
        f"--{fronteira}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{nome}\"\r\n"
        f"Content-Type: application/pdf\r\n\r\n"
    ).encode() + conteudo + f"\r\n--{fronteira}--\r\n".encode()
    req = urllib.request.Request(
        url, data=corpo, method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={fronteira}", "Accept": "application/json"},
    )
    return _abrir(req, 120)


def enviar_para_assinatura(caminho_pdf, email_colaborador, nome_colaborador, progresso=None, devolucao=False,
                           email_responsavel=None):
    """Envia o PDF para assinatura. Em modo simulação, só descreve o envio.

    `progresso` é o dicionário salvo de uma tentativa anterior (uuid_documento,
    etapas_ok); as etapas já concluídas são puladas. Em caso de falha, lança
    ErroEnvio com o progresso atualizado.
    """
    cfg = _cfg()
    lista = signatarios(email_colaborador, email_responsavel)
    mensagem = (
        f"Olá! Segue o Termo de Uso, Guarda e Devolução de Equipamento de "
        f"{nome_colaborador} ({'devolução' if devolucao else 'entrega'} de equipamento) para assinatura."
    )

    if not cfg["enabled"]:
        return {
            "modo": "simulacao",
            "enviado": False,
            "aviso": "D4Sign desativado (V1). Nada foi enviado.",
            "arquivo": os.path.basename(caminho_pdf),
            "signatarios": [s["email"] for s in lista],
        }

    faltando = [k for k in ("token", "cofre") if not cfg[k]]
    if faltando:
        raise ErroEnvio(f"Configuração D4Sign incompleta: {faltando}", {})

    prog = {"uuid_documento": (progresso or {}).get("uuid_documento"),
            "etapas_ok": list((progresso or {}).get("etapas_ok", []))}
    etapa = None
    try:
        etapa = "upload"
        if etapa not in prog["etapas_ok"]:
            extras = {"uuid_folder": cfg["pasta"]} if cfg["pasta"] else None
            up = _post_arquivo(_url(cfg, f"/documents/{cfg['cofre']}/upload"), caminho_pdf, extras)
            if not up.get("uuid"):
                raise RuntimeError(f"Upload na D4Sign não devolveu o uuid do documento: {up}")
            prog["uuid_documento"] = up["uuid"]
            prog["etapas_ok"].append(etapa)
        doc = prog["uuid_documento"]

        etapa = "signatarios"
        if etapa not in prog["etapas_ok"]:
            _post_json(_url(cfg, f"/documents/{doc}/createlist"), {"signers": lista})
            prog["etapas_ok"].append(etapa)

        etapa = "envio"
        if etapa not in prog["etapas_ok"]:
            _post_json(_url(cfg, f"/documents/{doc}/sendtosigner"),
                       {"message": mensagem, "skip_email": "0", "workflow": "0"})
            prog["etapas_ok"].append(etapa)
    except Exception as e:
        raise ErroEnvio(f"Etapa '{etapa}': {e}", prog) from None

    return {"modo": "producao", "enviado": True, "status": "aguardando",
            "signatarios": [s["email"] for s in lista], "assinaram": [], **prog}


# Situação do documento na D4Sign (GET /documents/{uuid}): 1 Processando, 2 Aguardando signatários,
# 3 Aguardando assinaturas, 4 Finalizado, 5 Arquivado, 6 Cancelado, 7 Editando. Só "4" confirma o finalizado.
STATUS_FINALIZADO = "4"


def status_documento(uuid_documento):
    """Consulta a situação do documento na API (confere o aviso "finalizado" do webhook antes de gravar).

    Devolve {"status_id": "4", "status_nome": "Finalizado"}. Levanta RuntimeError se a consulta não for possível
    (sem token, D4Sign fora do ar, documento não encontrado ou resposta sem status)."""
    cfg = _cfg()
    if not cfg["token"]:
        raise RuntimeError("D4SIGN_TOKEN_API vazio: não dá para conferir o documento na D4Sign.")
    if not uuid_documento:
        raise RuntimeError("Aviso sem o uuid do documento.")
    req = urllib.request.Request(_url(cfg, f"/documents/{urllib.parse.quote(uuid_documento, safe='')}"),
                                 method="GET", headers={"Accept": "application/json"})
    resposta = _abrir(req, 30)
    doc = resposta[0] if isinstance(resposta, list) and resposta else resposta
    if not isinstance(doc, dict) or not str(doc.get("statusId") or "").strip():
        raise RuntimeError("A D4Sign não informou a situação do documento.")
    return {"status_id": str(doc["statusId"]).strip(), "status_nome": str(doc.get("statusName") or "")}
