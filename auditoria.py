"""Auditoria geral do sistema (governança): quem fez o quê, quando, de onde, em quê e com qual resultado.

Como funciona
  - Cada ação vira um registro numa linha JSON. O sistema só ACRESCENTA linhas: não existe tela nem rota
    para editar ou apagar registros. Nada é apagado por prazo (veja RETENCAO_ANOS: é a política informada).
  - Os registros ficam em arquivos mensais (saida/auditoria/auditoria-AAAA-MM.jsonl). O arquivo antigo
    auditoria.jsonl, se existir, continua valendo como o primeiro trecho da sequência.
  - Encadeamento: cada registro guarda o hash SHA-256 do anterior, inclusive na virada do mês. Alterar,
    remover ou reordenar uma linha quebra a sequência a partir dali, e verificar() aponta o número.
  - Selos: uma vez por dia (e quando alguém pede na tela) o sistema grava em selos.jsonl o número e o hash
    do último registro, e pode mandar esse selo por e-mail (AUDITORIA_SELO_EMAILS). Quem reescrever o
    arquivo inteiro, recalculando todos os hashes, não consegue apagar os selos que já saíram por e-mail.
  - Dados pessoais: CPF é mascarado, senhas, códigos, fotos e arquivos nunca entram no log.

Verificação independente (sem o sistema no ar), por exemplo num pacote de evidências exportado:
    python auditoria.py verificar <pasta com os arquivos .jsonl>
"""

import hashlib
import io
import json
import os
import re
import sys
import threading
import zipfile
from datetime import date, datetime, timedelta

try:
    from segredos import mascarar as _ocultar_chaves
except ImportError:  # verificador avulso no pacote de evidências: roda sem o resto do sistema
    def _ocultar_chaves(texto):
        return texto

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PASTA = os.environ.get("AUDITORIA_PASTA") or os.path.join(BASE_DIR, "saida", "auditoria")
LEGADO = "auditoria.jsonl"
ARQ_SELOS = "selos.jsonl"
RE_SEGMENTO = re.compile(r"^auditoria-(\d{4})-(\d{2})\.jsonl$")
VERSAO_REGISTRO = 2
RETENCAO_ANOS = int(os.environ.get("AUDITORIA_RETENCAO_ANOS") or 10)

CATEGORIAS = {
    "acesso": "Acesso e login",
    "seguranca": "Segurança",
    "usuarios": "Usuários e permissões",
    "termos": "Termos",
    "assinatura": "Assinatura (D4Sign)",
    "comparativos": "Comparativos",
    "inventario": "Controle de ativos",
    "estoque": "Estoque",
    "exclusao": "Exclusões",
    "dados": "Consulta e exportação de dados",
    "auditoria": "Auditoria",
    "sistema": "Sistema",
}
CRITICIDADES = {"info": "Informativo", "aviso": "Atenção", "critico": "Crítico"}
RESULTADOS = {"sucesso": "Sucesso", "falha": "Falha", "negado": "Negado"}

# acao -> (rótulo, categoria, criticidade)
ACOES = {
    # acesso
    "login_senha_ok": ("Senha conferida, código de login enviado", "acesso", "info"),
    "login_falhou": ("Tentativa de login recusada", "acesso", "aviso"),
    "login_codigo_invalido": ("Código de login recusado", "acesso", "aviso"),
    "login_concluido": ("Login realizado", "acesso", "info"),
    "logout": ("Saída do sistema", "acesso", "info"),
    "sessao_encerrada": ("Sessão encerrada pelo sistema (senha trocada ou acesso removido)", "acesso", "aviso"),
    "senha_codigo_solicitado": ("Código para criar ou redefinir senha enviado", "acesso", "aviso"),
    "senha_pedido_recusado": ("Pedido de senha para e-mail sem acesso", "acesso", "aviso"),
    "senha_codigo_invalido": ("Código de senha recusado", "acesso", "aviso"),
    "senha_definida": ("Senha criada ou redefinida", "acesso", "aviso"),
    "senha_alterada": ("Senha trocada em Minha conta", "acesso", "aviso"),
    "senha_link_invalido": ("Link de senha inválido ou vencido usado", "acesso", "aviso"),
    # usuários e permissões
    "usuario_incluido": ("Usuário incluído", "usuarios", "aviso"),
    "usuario_editado": ("Usuário editado (nome, perfil ou permissão)", "usuarios", "aviso"),
    "usuario_inativado": ("Usuário inativado", "usuarios", "critico"),
    "usuario_reativado": ("Usuário reativado", "usuarios", "aviso"),
    "usuario_status": ("Inativação ou reativação de usuário", "usuarios", "aviso"),
    "senha_link_enviado": ("Link para criar ou redefinir senha enviado", "usuarios", "aviso"),
    # segurança
    "origem_recusada": ("Requisição vinda de outro site recusada", "seguranca", "critico"),
    "acesso_negado": ("Acesso negado a área restrita", "seguranca", "aviso"),
    "webhook_recusado": ("Chamada da D4Sign recusada (assinatura, prazo ou situação não confere)", "seguranca", "critico"),
    "login_bloqueado": ("Login bloqueado por excesso de senhas erradas", "seguranca", "critico"),
    "limite_excedido": ("Requisições demais do mesmo computador (limite por IP)", "seguranca", "aviso"),
    # termos e assinatura
    "termo_gerado": ("Termo gerado", "termos", "info"),
    "termo_reenviado": ("Reenvio do termo para assinatura", "termos", "info"),
    "assinatura_atualizada": ("Situação da assinatura atualizada pela D4Sign", "assinatura", "info"),
    # comparativos
    "comparativo_gerado": ("Comparativo entrega x devolução gerado", "comparativos", "info"),
    "comparativo_liberacao": ("Decisão de liberação registrada", "comparativos", "aviso"),
    # controle de ativos
    "modelo_cadastrado": ("Modelo de ativo cadastrado", "inventario", "info"),
    "modelo_removido": ("Modelo de ativo removido", "inventario", "aviso"),
    "item_incluido": ("Item incluído para colaborador", "inventario", "info"),
    "item_editado": ("Item do colaborador corrigido", "inventario", "info"),
    "item_trocado": ("Troca de equipamento registrada", "inventario", "info"),
    "item_baixado": ("Baixa de item (devolução ou perda)", "inventario", "aviso"),
    "bonus_registrado": ("Bônus de cuidado registrado", "inventario", "info"),
    "bonus_cancelado": ("Bônus de cuidado cancelado", "inventario", "aviso"),
    "pilhas_registrada": ("Troca de pilhas registrada", "inventario", "info"),
    "pilhas_cancelada": ("Troca de pilhas cancelada", "inventario", "aviso"),
    "upgrade_registrado": ("Upgrade de equipamento registrado", "inventario", "info"),
    "termo_anexado": ("Termo assinado anexado ao colaborador", "inventario", "info"),
    "anexo_desconsiderado": ("Anexo desconsiderado", "inventario", "aviso"),
    "situacao_colaborador": ("Situação do colaborador alterada", "inventario", "aviso"),
    "planilha_importada": ("Importação de planilha", "inventario", "aviso"),
    # estoque
    "estoque_item_cadastrado": ("Item cadastrado no estoque", "estoque", "info"),
    "estoque_item_editado": ("Item do estoque editado", "estoque", "info"),
    "estoque_movimentado": ("Movimentação manual de estoque", "estoque", "info"),
    "estoque_item_arquivado": ("Item do estoque arquivado ou reativado", "estoque", "info"),
    "descarte_registrado": ("Ativo separado para descarte", "estoque", "aviso"),
    "ativo_descartado": ("Ativo descartado (destino final registrado)", "estoque", "aviso"),
    "descarte_cancelado": ("Descarte cancelado", "estoque", "aviso"),
    # exclusões (registros já existentes antes da auditoria geral)
    "exclusao_solicitada": ("Exclusão de termo solicitada (código enviado)", "exclusao", "aviso"),
    "exclusao_codigo_invalido": ("Código de exclusão recusado", "exclusao", "aviso"),
    "exclusao_bloqueada": ("Exclusão de termo bloqueada", "exclusao", "aviso"),
    "termo_excluido": ("Termo excluído", "exclusao", "critico"),
    "exclusao_falhou": ("Falha ao apagar os arquivos do termo", "exclusao", "critico"),
    "exclusao_item_solicitada": ("Exclusão de item do estoque solicitada (código enviado)", "exclusao", "aviso"),
    "exclusao_item_codigo_invalido": ("Código de exclusão de item do estoque recusado", "exclusao", "aviso"),
    "item_estoque_excluido": ("Item do estoque excluído", "exclusao", "critico"),
    # consulta e exportação de dados pessoais
    "termo_pdf_aberto": ("PDF de termo aberto ou baixado", "dados", "info"),
    "anexo_aberto": ("Anexo de colaborador aberto", "dados", "info"),
    "termo_controle_aberto": ("Termo atualizado do Controle de ativos aberto", "dados", "info"),
    "comparativo_aberto": ("Comparativo aberto", "dados", "info"),
    "colaborador_consultado": ("Ficha de colaborador consultada", "dados", "info"),
    "colaborador_m365_consultado": ("Dados do colaborador buscados no Microsoft 365", "dados", "info"),
    "exportacao_csv": ("Exportação de planilha (CSV)", "dados", "aviso"),
    "assistente_consultado": ("Pergunta ao assistente de IA", "dados", "info"),
    # a própria auditoria
    "auditoria_consultada": ("Auditoria consultada", "auditoria", "info"),
    "auditoria_exportada": ("Auditoria exportada (CSV)", "auditoria", "aviso"),
    "auditoria_pacote": ("Pacote de evidências da auditoria baixado", "auditoria", "aviso"),
    "auditoria_verificada": ("Integridade da auditoria verificada", "auditoria", "info"),
    "auditoria_selada": ("Selo de integridade emitido", "auditoria", "info"),
    "auditoria_integridade_falhou": ("Integridade da auditoria QUEBRADA", "auditoria", "critico"),
    # sistema
    "sistema_iniciado": ("Sistema iniciado", "sistema", "info"),
    "requisicao": ("Outra ação no sistema", "sistema", "info"),
}

_trava = threading.Lock()
_cache_verificacao = {"chave": None, "resultado": None}


# ---------------------------------------------------------------- utilidades
def _agora():
    try:
        import gerador
        return datetime.now(gerador.FUSO)
    except Exception:
        return datetime.now().astimezone()


def rotulo(acao):
    return ACOES.get(acao, (acao,))[0]


def categoria(acao):
    return ACOES.get(acao, (None, "sistema"))[1]


def criticidade(acao):
    return ACOES.get(acao, (None, None, "info"))[2]


def _hash(registro):
    corpo = {k: v for k, v in registro.items() if k != "hash"}
    return hashlib.sha256(json.dumps(corpo, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


RE_CPF = re.compile(r"(?<!\d)(\d{3})\.?(\d{3})\.?(\d{3})-?(\d{2})(?!\d)")
CHAVES_OMITIDAS = ("senha", "confirmacao", "codigo", "token", "segredo", "secret", "foto", "fotos", "anexo_base64",
                   "conteudo", "base64", "mensagens", "pdf_base64", "contexto")
CHAVES_MASCARADAS = ("cpf", "rg", "telefone", "celular")


def mascarar_cpf(texto):
    return RE_CPF.sub(lambda m: f"***.{m.group(2)}.{m.group(3)}-**", texto)


def limpar(valor, nivel=0):
    """Tira do que vai para o log tudo que não deve ficar guardado: senhas, códigos, fotos, arquivos, CPF inteiro."""
    if isinstance(valor, dict):
        if nivel >= 6:
            return f"[{len(valor)} campo(s)]"
        saida = {}
        for k, v in list(valor.items())[:40]:
            chave = str(k)[:60]
            baixa = chave.lower()
            if any(baixa == c or baixa.startswith(c + "_") or baixa.endswith("_" + c) for c in CHAVES_OMITIDAS):
                saida[chave] = "[omitido]"
            elif any(c in baixa for c in CHAVES_MASCARADAS) and isinstance(v, str) and "mascarad" not in baixa:
                digitos = re.sub(r"\D", "", v)
                saida[chave] = mascarar_cpf(v) if len(digitos) == 11 and "cpf" in baixa else (f"***{digitos[-2:]}" if digitos else "")
            else:
                saida[chave] = limpar(v, nivel + 1)
        return saida
    if isinstance(valor, (list, tuple)):
        if nivel >= 6 or len(valor) > 50:
            return f"[{len(valor)} item(ns)]"
        return [limpar(v, nivel + 1) for v in valor]
    if isinstance(valor, str):
        if valor.startswith("data:"):
            return "[arquivo omitido]"
        texto = _ocultar_chaves(mascarar_cpf(valor))  # chave do .env nunca entra no log
        return texto if len(texto) <= 500 else texto[:500] + "…"
    if isinstance(valor, (int, float, bool)) or valor is None:
        return valor
    return str(valor)[:200]


# ---------------------------------------------------------------- arquivos
def _segmentos(pasta=None):
    """Arquivos da sequência, na ordem: o legado (se houver) e depois os mensais."""
    pasta = pasta or PASTA
    try:
        nomes = os.listdir(pasta)
    except FileNotFoundError:
        return []
    mensais = sorted(n for n in nomes if RE_SEGMENTO.match(n))
    return ([os.path.join(pasta, LEGADO)] if LEGADO in nomes else []) + [os.path.join(pasta, n) for n in mensais]


def _arquivo(quando=None):
    """Arquivo do mês em que o registro é gravado."""
    quando = quando or _agora()
    return os.path.join(PASTA, f"auditoria-{quando:%Y-%m}.jsonl")


def _ultima_linha(caminho):
    """Lê só o fim do arquivo (o log pode ter anos de registros)."""
    with open(caminho, "rb") as f:
        f.seek(0, os.SEEK_END)
        fim = f.tell()
        bloco, dados = 4096, b""
        pos = fim
        while pos > 0:
            ler = min(bloco, pos)
            pos -= ler
            f.seek(pos)
            dados = f.read(ler) + dados
            linhas = [l for l in dados.split(b"\n") if l.strip()]
            if len(linhas) >= 2 or (pos == 0 and linhas):
                return json.loads(linhas[-1].decode("utf-8"))
    return None


def _ultimo_registro():
    for caminho in reversed(_segmentos()):
        try:
            r = _ultima_linha(caminho)
        except (OSError, ValueError):
            r = None
        if r:
            return r
    return {}


def _ler_arquivo(caminho):
    try:
        with open(caminho, encoding="utf-8") as f:
            for n, linha in enumerate(f, 1):
                if linha.strip():
                    try:
                        yield json.loads(linha)
                    except ValueError:
                        yield {"_corrompido": True, "_linha": n, "_arquivo": os.path.basename(caminho)}
    except FileNotFoundError:
        return


def _todos(pasta=None):
    for caminho in _segmentos(pasta):
        yield from _ler_arquivo(caminho)


# ---------------------------------------------------------------- gravação
def registrar(acao, por, por_nome, ip, ip_encaminhado, navegador, detalhes, resultado="sucesso", alvo="",
              contexto=None):
    """Acrescenta um registro. Erro de gravação sobe para quem chamou: ação sensível não segue sem log."""
    with _trava:
        ultimo = _ultimo_registro()
        agora = _agora()
        registro = {
            "seq": (ultimo.get("seq") or 0) + 1,
            "em": agora.isoformat(timespec="seconds"),
            "acao": acao, "categoria": categoria(acao), "criticidade": criticidade(acao),
            "resultado": resultado if resultado in RESULTADOS else "sucesso",
            "por": (por or "")[:160], "por_nome": (por_nome or "")[:160],
            "ip": ip or "", "ip_encaminhado": (ip_encaminhado or "")[:200], "navegador": (navegador or "")[:300],
            "alvo": limpar(alvo or ""), "detalhes": limpar(detalhes or {}), "contexto": limpar(contexto or {}),
            "versao": VERSAO_REGISTRO, "anterior": ultimo.get("hash", ""),
        }
        registro["hash"] = _hash(registro)
        os.makedirs(PASTA, exist_ok=True)
        destino = _arquivo(agora)
        mensais = [s for s in _segmentos() if RE_SEGMENTO.match(os.path.basename(s))]
        if mensais and os.path.basename(mensais[-1]) > os.path.basename(destino):
            destino = mensais[-1]  # relógio voltou no tempo: nunca grava num mês anterior ao último arquivo
        with open(destino, "a", encoding="utf-8") as f:
            f.write(json.dumps(registro, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
    return registro


# ---------------------------------------------------------------- leitura e consulta
def normalizar(r):
    """Registro pronto para a tela: preenche o que os registros antigos (versão 1) não tinham."""
    acao = r.get("acao", "")
    return {**r, "categoria": r.get("categoria") or categoria(acao),
            "criticidade": r.get("criticidade") or criticidade(acao),
            "resultado": r.get("resultado") or ("falha" if acao in ("exclusao_codigo_invalido", "exclusao_bloqueada",
                                                                     "exclusao_falhou", "exclusao_item_codigo_invalido")
                                                else "sucesso"),
            "acao_rotulo": rotulo(acao), "resumo": resumo_detalhes(r)}


def listar(limite=1000):
    """Registros do mais recente para o mais antigo."""
    saida = []
    for caminho in reversed(_segmentos()):
        saida.extend(reversed([r for r in _ler_arquivo(caminho) if not r.get("_corrompido")]))
        if len(saida) >= limite:
            break
    return saida[:limite]


def _data(valor):
    try:
        return date.fromisoformat(str(valor)[:10])
    except ValueError:
        return None


def _segmentos_do_periodo(de, ate):
    escolhidos = []
    for caminho in _segmentos():
        m = RE_SEGMENTO.match(os.path.basename(caminho))
        if not m:  # legado: pode ter qualquer data
            escolhidos.append(caminho)
            continue
        inicio = date(int(m.group(1)), int(m.group(2)), 1)
        fim = (inicio.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        if (not de or fim >= de) and (not ate or inicio <= ate):
            escolhidos.append(caminho)
    return escolhidos


def consultar(de=None, ate=None, categoria_=None, usuario=None, resultado=None, criticidade_=None, acao=None,
              texto=None, pagina=1, por_pagina=50):
    """Filtra os registros e devolve a página pedida, mais o resumo do período filtrado (para os indicadores)."""
    de, ate = _data(de) if de else None, _data(ate) if ate else None
    texto = (texto or "").strip().lower()
    achados, usuarios = [], {}
    for caminho in _segmentos_do_periodo(de, ate):
        for r in _ler_arquivo(caminho):
            if r.get("_corrompido"):
                continue
            r = normalizar(r)
            dia = _data(r.get("em", ""))
            if r.get("por"):
                usuarios.setdefault(r["por"], r.get("por_nome") or r["por"])
            if (de and (not dia or dia < de)) or (ate and (not dia or dia > ate)):
                continue
            if categoria_ and r["categoria"] != categoria_:
                continue
            if usuario and r.get("por") != usuario:
                continue
            if resultado and r["resultado"] != resultado and not (resultado == "problema" and r["resultado"] != "sucesso"):
                continue
            if criticidade_ and r["criticidade"] != criticidade_:
                continue
            if acao and r.get("acao") != acao:
                continue
            if texto and texto not in " ".join(str(x) for x in (r["acao_rotulo"], r.get("por"), r.get("por_nome"),
                                                                 r.get("ip"), r.get("ip_encaminhado"), r["resumo"],
                                                                 r.get("alvo"), r.get("seq"))).lower():
                continue
            achados.append(r)
    achados.sort(key=lambda r: r.get("seq") or 0, reverse=True)

    por_categoria, por_usuario, por_dia = {}, {}, {}
    for r in achados:
        por_categoria[r["categoria"]] = por_categoria.get(r["categoria"], 0) + 1
        quem = r.get("por_nome") or r.get("por") or "—"
        por_usuario[quem] = por_usuario.get(quem, 0) + 1
        dia = (r.get("em") or "")[:10]
        por_dia[dia] = por_dia.get(dia, 0) + 1
    resumo = {
        "total": len(achados),
        "falhas": sum(r["resultado"] in ("falha", "negado") for r in achados),
        "criticos": sum(r["criticidade"] == "critico" for r in achados),
        "logins": sum(r.get("acao") == "login_concluido" for r in achados),
        "logins_recusados": sum(r.get("acao") in ("login_falhou", "login_codigo_invalido") for r in achados),
        "usuarios_ativos": len({r.get("por") for r in achados if r.get("por") and "@" in r.get("por", "")}),
        "por_categoria": sorted(por_categoria.items(), key=lambda x: -x[1]),
        "por_usuario": sorted(por_usuario.items(), key=lambda x: -x[1])[:10],
        "por_dia": sorted(por_dia.items())[-120:],
    }
    pagina = max(1, int(pagina or 1))
    por_pagina = min(max(10, int(por_pagina or 50)), 500)
    inicio = (pagina - 1) * por_pagina
    return {"registros": achados[inicio:inicio + por_pagina], "total": len(achados), "pagina": pagina,
            "por_pagina": por_pagina, "resumo": resumo, "usuarios": sorted(usuarios.items(), key=lambda x: x[1].lower()),
            "_todos": achados}


# ---------------------------------------------------------------- integridade e selos
def _ler_selos(pasta=None):
    caminho = os.path.join(pasta or PASTA, ARQ_SELOS)
    selos = []
    try:
        with open(caminho, encoding="utf-8") as f:
            for linha in f:
                if linha.strip():
                    try:
                        selos.append(json.loads(linha))
                    except ValueError:
                        selos.append({"_corrompido": True})
    except FileNotFoundError:
        pass
    return selos


def _chave_estado(pasta=None):
    chave = []
    for caminho in _segmentos(pasta) + [os.path.join(pasta or PASTA, ARQ_SELOS)]:
        try:
            st = os.stat(caminho)
            chave.append((caminho, st.st_size, st.st_mtime_ns))
        except FileNotFoundError:
            pass
    return tuple(chave)


def verificar(pasta=None, usar_cache=True):
    """Confere a sequência inteira (todos os meses) e os selos emitidos.

    Devolve {"ok", "total", "quebra_em", "motivo", "ultimo_seq", "ultimo_hash", "selos", "ultimo_selo",
             "arquivos", "tamanho_bytes", "primeiro_em", "ultimo_em", "verificado_em"}."""
    chave = _chave_estado(pasta)
    if usar_cache and pasta is None and _cache_verificacao["chave"] == chave:
        return _cache_verificacao["resultado"]
    anterior, esperado, hashes_por_seq, quebra, motivo = "", 0, {}, None, ""
    primeiro_em = ultimo_em = ""
    for r in _todos(pasta):
        esperado += 1
        if quebra:
            continue
        if r.get("_corrompido"):
            quebra, motivo = esperado, f"linha ilegível no arquivo {r['_arquivo']}"
        elif r.get("seq") != esperado:
            quebra, motivo = esperado, "registro faltando ou fora de ordem"
        elif r.get("anterior") != anterior:
            quebra, motivo = esperado, "encadeamento com o registro anterior não confere"
        elif r.get("hash") != _hash(r):
            quebra, motivo = esperado, "conteúdo do registro foi alterado"
        else:
            anterior = r["hash"]
            hashes_por_seq[r["seq"]] = r["hash"]
            primeiro_em = primeiro_em or r.get("em", "")
            ultimo_em = r.get("em", "")
    selos = _ler_selos(pasta)
    selo_anterior = ""
    if not quebra:
        for s in selos:
            if s.get("_corrompido") or s.get("anterior") != selo_anterior or s.get("selo_hash") != _hash_selo(s):
                quebra, motivo = s.get("seq") or esperado, "o arquivo de selos foi alterado"
                break
            if s.get("seq") and hashes_por_seq.get(s["seq"]) != s.get("hash"):
                quebra, motivo = s["seq"], f"registro nº {s['seq']} não bate com o selo de {s.get('em', '')[:10]}"
                break
            selo_anterior = s["selo_hash"]
    arquivos = _segmentos(pasta)
    resultado = {
        "ok": quebra is None, "total": esperado, "quebra_em": quebra, "motivo": motivo,
        "ultimo_seq": esperado if quebra is None else max(hashes_por_seq or {0: 0}),
        "ultimo_hash": anterior, "selos": len(selos), "ultimo_selo": selos[-1] if selos else None,
        "arquivos": len(arquivos), "tamanho_bytes": sum(os.path.getsize(a) for a in arquivos if os.path.exists(a)),
        "primeiro_em": primeiro_em, "ultimo_em": ultimo_em, "verificado_em": _agora().isoformat(timespec="seconds"),
    }
    if pasta is None:
        _cache_verificacao.update(chave=chave, resultado=resultado)
    return resultado


def _hash_selo(s):
    corpo = {k: v for k, v in s.items() if k != "selo_hash"}
    return hashlib.sha256(json.dumps(corpo, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def selar(origem="manual", por=""):
    """Grava um selo com o número e o hash do último registro. Não repete selo se nada mudou desde o último.

    Devolve (selo, novo?)."""
    with _trava:
        ultimo = _ultimo_registro()
        selos = _ler_selos()
        if not ultimo:
            return None, False
        if selos and selos[-1].get("seq") == ultimo.get("seq"):
            return selos[-1], False
        selo = {"n": len(selos) + 1, "em": _agora().isoformat(timespec="seconds"), "origem": origem, "por": por,
                "seq": ultimo["seq"], "hash": ultimo["hash"], "registro_em": ultimo.get("em", ""),
                "anterior": selos[-1].get("selo_hash", "") if selos else ""}
        selo["selo_hash"] = _hash_selo(selo)
        os.makedirs(PASTA, exist_ok=True)
        with open(os.path.join(PASTA, ARQ_SELOS), "a", encoding="utf-8") as f:
            f.write(json.dumps(selo, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
    _enviar_selo(selo)
    return selo, True


def emails_selo():
    return [e.strip() for e in (os.environ.get("AUDITORIA_SELO_EMAILS") or "").replace(";", ",").split(",") if e.strip()]


def _enviar_selo(selo):
    destinos = emails_selo()
    if not destinos:
        return
    try:
        import liberacao
        texto = (f"Selo de integridade nº {selo['n']} da auditoria do Sistema de Termos.\n\n"
                 f"Último registro: nº {selo['seq']} ({selo.get('registro_em', '')})\n"
                 f"Hash SHA-256: {selo['hash']}\nSelo emitido em: {selo['em']} ({selo['origem']})\n\n"
                 "Guarde este e-mail: ele prova como estava a auditoria nesta data. Se alguém alterar o log depois, "
                 "o número e o hash acima deixam de bater na verificação.\n\nSistema de Termos · Empresa")
        for destino in destinos:
            liberacao.enviar_email(destino, f"Selo de auditoria nº {selo['n']} · registro {selo['seq']}", texto)
    except Exception as e:  # o selo já está gravado; o e-mail é uma cópia extra
        print(f"[AUDITORIA] Selo gravado, mas o e-mail falhou: {e}", flush=True)


def alertar_quebra(v):
    """Avisa por e-mail quando a verificação encontra adulteração."""
    destinos = emails_selo()
    if not destinos or v.get("ok"):
        return
    try:
        import liberacao
        for destino in destinos:
            liberacao.enviar_email(destino, "ALERTA: auditoria do Sistema de Termos foi alterada",
                                   f"A verificação de integridade falhou no registro nº {v.get('quebra_em')}: "
                                   f"{v.get('motivo')}.\n\nCompare com o último selo recebido por e-mail e "
                                   "acione o time de tecnologia.\n\nSistema de Termos · Empresa")
    except Exception as e:
        print(f"[AUDITORIA] Falha ao enviar alerta de integridade: {e}", flush=True)


def iniciar_selo_diario(ao_selar=None):
    """Thread que sela a auditoria todo dia às 00:05 (e confere a integridade antes)."""
    def laco():
        import time
        while True:
            agora = _agora()
            proximo = (agora + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
            time.sleep(max(60, (proximo - agora).total_seconds()))
            try:
                v = verificar(usar_cache=False)
                if not v["ok"]:
                    alertar_quebra(v)
                selo, novo = selar("diário", "sistema")
                if ao_selar:
                    ao_selar(selo, novo, v)
            except Exception as e:
                print(f"[AUDITORIA] Falha no selo diário: {e}", flush=True)
    threading.Thread(target=laco, name="selo-auditoria", daemon=True).start()


# ---------------------------------------------------------------- textos e exportação
def resumo_detalhes(r):
    """Texto de uma linha com os detalhes do registro, para a tela e o CSV."""
    d, partes = r.get("detalhes") or {}, []
    if not isinstance(d, dict):
        return str(d)
    t = d.get("termo")
    if isinstance(t, dict):
        partes.append(f"{t.get('tipo_termo', '').capitalize()} de {t.get('colaborador', '')} "
                      f"(CPF {t.get('cpf_mascarado', '')}), gerado em {t.get('gerado_em', '')} por {t.get('gerado_por', '')}")
        itens = [" ".join(p for p in (i.get("tipo"), i.get("marca_modelo"), i.get("patrimonio")) if p)
                 for i in t.get("itens", []) if isinstance(i, dict)]
        if itens:
            partes.append("Itens: " + "; ".join(itens))
        partes.append(f"PDF {t.get('pdf', '')} (SHA-256 {t.get('sha256_pdf', '')})")
    elif t:
        partes.append(f"Termo {t}")
    rotulos = (("colaborador", "Colaborador"), ("tipo_termo", "Tipo"), ("itens", "Itens"), ("item", "Item"),
               ("decisao", "Decisão"), ("resultado", "Resultado"), ("evento", "Evento"), ("status", "Situação"),
               ("motivo", "Motivo"),
               ("justificativa", "Justificativa"), ("erro", "Erro"), ("destino", "Destino"), ("local", "Local"),
               ("data", "Data"), ("documento", "Documento"), ("arquivo", "Arquivo"), ("email_tentado", "E-mail informado"),
               ("tela", "Tela"), ("filtros", "Filtros"), ("linhas", "Linhas"), ("selo", "Selo"))
    usados = {"termo"}
    for chave, nome in rotulos:
        v = d.get(chave)
        if v not in (None, "", [], {}):
            usados.add(chave)
            if isinstance(v, list):
                v = "; ".join(str(x) for x in v)
            elif isinstance(v, dict):
                v = ", ".join(f"{k}={x}" for k, x in v.items() if x not in (None, ""))
            partes.append(f"{nome}: {v}")
    corpo = d.get("dados")
    if isinstance(corpo, dict):
        usados.add("dados")
        simples = [f"{k}={v}" for k, v in corpo.items() if isinstance(v, (str, int, float)) and str(v).strip()]
        if simples:
            partes.append("Dados: " + ", ".join(simples)[:400])
    alvo = r.get("alvo")
    if alvo and not partes:
        partes.append(str(alvo))
    return " · ".join(partes)


CABECALHO_CSV = ["Nº", "Quando", "Categoria", "Ação", "Criticidade", "Resultado", "Quem", "E-mail", "IP",
                 "IP encaminhado", "Navegador", "Alvo", "Detalhes", "Método", "Rota", "Sessão", "Hash", "Hash anterior"]


def linha_csv(r):
    r = normalizar(r)
    ctx = r.get("contexto") or {}
    return [r.get("seq"), r.get("em"), CATEGORIAS.get(r["categoria"], r["categoria"]), r["acao_rotulo"],
            CRITICIDADES.get(r["criticidade"], r["criticidade"]), RESULTADOS.get(r["resultado"], r["resultado"]),
            r.get("por_nome"), r.get("por"), r.get("ip"), r.get("ip_encaminhado"), r.get("navegador"), r.get("alvo"),
            r["resumo"], ctx.get("metodo", ""), ctx.get("rota", ""), ctx.get("sessao", ""), r.get("hash"), r.get("anterior")]


LEIA_ME = """PACOTE DE EVIDÊNCIAS DA AUDITORIA · Sistema de Termos (Empresa)

Conteúdo
  auditoria*.jsonl       registros, um por linha, na ordem (o legado auditoria.jsonl vem antes dos mensais)
  selos.jsonl            selos de integridade (número e hash do último registro em cada data)
  MANIFESTO.json         SHA-256 de cada arquivo deste pacote e o resultado da verificação na hora da geração
  verificar_auditoria.py programa de verificação (Python 3, sem dependências)

Como conferir
  1. python verificar_auditoria.py verificar .
  2. Compare o número e o hash do último selo com os e-mails de selo recebidos (AUDITORIA_SELO_EMAILS).
  3. Compare o SHA-256 dos arquivos com o MANIFESTO.json.

Cada registro guarda o hash do anterior: alterar, remover ou trocar a ordem de qualquer linha faz a verificação
apontar o número do registro a partir do qual a sequência deixa de conferir.
"""


def pacote_evidencias(gerado_por=""):
    """ZIP com os arquivos brutos, selos, manifesto e o verificador: para auditor externo ou guarda fora do servidor."""
    v = verificar(usar_cache=False)
    buf = io.BytesIO()
    manifesto = {"gerado_em": _agora().isoformat(timespec="seconds"), "gerado_por": gerado_por,
                 "verificacao": v, "arquivos": []}
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for caminho in _segmentos() + [os.path.join(PASTA, ARQ_SELOS)]:
            if not os.path.exists(caminho):
                continue
            with open(caminho, "rb") as f:
                conteudo = f.read()
            nome = os.path.basename(caminho)
            z.writestr(nome, conteudo)
            manifesto["arquivos"].append({"arquivo": nome, "bytes": len(conteudo),
                                          "sha256": hashlib.sha256(conteudo).hexdigest()})
        with open(os.path.abspath(__file__), "rb") as f:
            z.writestr("verificar_auditoria.py", f.read())
        z.writestr("MANIFESTO.json", json.dumps(manifesto, ensure_ascii=False, indent=2))
        z.writestr("LEIA-ME.txt", LEIA_ME)
    return buf.getvalue(), v


# ---------------------------------------------------------------- linha de comando
if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "verificar":
        alvo = sys.argv[2] if len(sys.argv) > 2 else PASTA
        res = verificar(alvo, usar_cache=False)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        print("\nINTEGRIDADE OK" if res["ok"] else f"\nINTEGRIDADE QUEBRADA no registro nº {res['quebra_em']}: {res['motivo']}")
        sys.exit(0 if res["ok"] else 1)
    print(__doc__)
