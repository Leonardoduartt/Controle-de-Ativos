"""Comparativo entre o termo de ENTREGA e o termo de DEVOLUÇÃO de um colaborador.

1) ler_termo(): extrai do PDF (gerado por este sistema, assinado ou não) o tipo do
   termo, o colaborador, os itens da Cláusula 1.1 e o checklist do Anexo I.
2) comparar(): confronta os dois e classifica cada diferença:
     pendencia -> deixa o resultado PENDENTE
     atencao   -> aparece no relatório, mas não bloqueia
     info      -> só registro
   Resultado: "Liberado" se não houver nenhuma pendência; senão "Pendente".

Regras (combinadas com a área responsável):
  - ativo ou acessório entregue e não devolvido (ou em quantidade menor) -> pendência;
  - item do checklist OK na entrega e com Avaria/Falha na devolução       -> pendência;
  - estado de conservação: "Novo (Lacrado)" e "Excelente" valem o mesmo nível;
    cair 1 nível (ex.: Excelente -> Bom) é atenção (desgaste natural, Cláusula 7);
    cair 2 níveis ou mais (ex.: Excelente -> Recondicionado) é pendência.
"""

import io
import re
import unicodedata
from datetime import date

from pypdf import PdfReader

import gerador

CABECALHO = "TERMO DE USO, GUARDA E DEVOLUÇÃO DE EQUIPAMENTO"
NIVEL_ESTADO = {"novo": 3, "excelente": 3, "bom": 2, "recondicionado": 1}
ROTULO_STATUS = {"ok": "OK", "avaria": "Avaria", "falha": "Falha", "na": "Não se aplica", "": "não informado"}


class TermoInvalido(ValueError):
    """O arquivo não é um termo gerado por este sistema (ou não foi possível lê-lo)."""


# ---------------------------------------------------------------- leitura do PDF
def _sem_acento(s):
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()


def _chave(s):
    """Normaliza patrimônio/nome para comparar ('pat-001 ' == 'PAT001')."""
    return re.sub(r"[^a-z0-9]", "", _sem_acento(s or ""))


def _nivel(estado):
    for chave, n in NIVEL_ESTADO.items():
        if _sem_acento(estado or "").startswith(chave):
            return n
    return None


def _linhas(texto):
    out = []
    for l in texto.splitlines():
        l = l.strip()
        if not l or l.startswith(CABECALHO):
            continue
        out.append(re.sub(r"^[••·▪●-]\s*", "", l))  # tira o marcador da lista
    return out


def _status(texto):
    """'( ) OK (x) Avaria Risco' -> ('avaria', 'Risco')."""
    m = re.search(r"\(\s*(x?)\s*\)\s*(OK|Sim)\s*\(\s*(x?)\s*\)\s*(Avaria|Falha|Não)", texto, re.I)
    if not m:
        return None, texto.strip()
    if m.group(1).lower() == "x":
        st = "ok"
    elif m.group(3).lower() == "x":
        st = "avaria" if m.group(4).lower() == "avaria" else "falha"
    else:
        st = "na"
    obs = texto[m.end():].strip()
    if obs.lower().startswith("não se aplica"):
        st, obs = "na", obs[len("não se aplica"):].lstrip("; ").strip()
    return st, obs


def ler_termo(conteudo, nome_arquivo=""):
    """Lê o PDF de um termo e devolve um dicionário com os dados encontrados."""
    if not conteudo.startswith(b"%PDF"):
        raise TermoInvalido(f"“{nome_arquivo}” não é um arquivo PDF.")
    try:
        texto = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(conteudo)).pages)
    except Exception as e:
        raise TermoInvalido(f"Não foi possível ler “{nome_arquivo}”: {e}") from None
    if CABECALHO not in texto or "COLABORADOR" not in texto:
        raise TermoInvalido(f"“{nome_arquivo}” não parece ser um Termo de Uso, Guarda e Devolução gerado por este sistema.")
    plano = re.sub(r"\s+", " ", texto)
    if "objeto a devolução" in plano or "CHECKLIST DE DEVOLUÇÃO" in plano:
        tipo = "devolucao"
    elif "objeto a entrega" in plano:
        tipo = "entrega"
    else:
        raise TermoInvalido(f"Não foi possível identificar se “{nome_arquivo}” é de entrega ou de devolução.")

    linhas = _linhas(texto)
    termo = {"arquivo": nome_arquivo, "tipo_termo": tipo, "colaborador": {}, "data": None,
             "ativos": [], "acessorios": [], "avisos": []}

    # Colaborador (primeira ocorrência depois de "COLABORADOR (A)")
    ini = next(i for i, l in enumerate(linhas) if l.startswith("2.") and "COLABORADOR" in l or l.startswith("COLABORADOR"))
    for l in linhas[ini + 1:ini + 12]:
        for rotulo, chave in (("Nome", "nome"), ("CPF", "cpf"), ("RG", "rg"), ("Data Início na empresa", "data_inicio")):
            if l.startswith(rotulo + ":"):
                termo["colaborador"][chave] = l.split(":", 1)[1].strip()
    m = re.search(r"Cidade - UF, (\d{1,2}) de (\w+) de (\d{4})", plano)
    if m and m.group(2).lower() in gerador.MESES:
        termo["data"] = date(int(m.group(3)), gerador.MESES.index(m.group(2).lower()) + 1, int(m.group(1))).isoformat()

    # Cláusula 1.1: blocos "Equipamento:" / "Acessório:" até a Cláusula 2
    i11 = next((i for i, l in enumerate(linhas) if l.startswith("1.1.")), None)
    i2 = next((i for i, l in enumerate(linhas) if l.startswith("CLÁUSULA 2")), len(linhas))
    atual, campo = None, None
    rotulos = {"Marca/Modelo": "marca_modelo", "Número de patrimônio ou série": "patrimonio", "Quantidade": "quantidade"}
    for l in linhas[(i11 or 0) + 1:i2]:
        rot, _, valor = l.partition(":")
        rot, valor = rot.strip(), valor.strip()
        if rot == "Equipamento":
            atual = {"tipo": valor, "marca_modelo": "", "patrimonio": "", "estado": "", "checklist": {}}
            termo["ativos"].append(atual); campo = "tipo"
        elif rot == "Acessório":
            atual = {"tipo": valor, "nome": valor, "marca_modelo": "", "patrimonio": "", "estado": "", "quantidade": 1}
            termo["acessorios"].append(atual); campo = "nome"
        elif atual is not None and rot in rotulos:
            campo = rotulos[rot]
            atual[campo] = int(valor) if campo == "quantidade" and valor.isdigit() else valor
        elif atual is not None and rot.startswith("Estado de conservação"):
            campo = "estado"; atual["estado"] = valor
        elif rot == "Acessórios" and atual is not None:  # termos antigos: "Acessórios: Mouse, Teclado"
            campo = None
            for nome in [n.strip() for n in valor.split(",") if n.strip() and n.strip().lower() != "nenhum"]:
                termo["acessorios"].append({"tipo": nome, "nome": nome, "marca_modelo": "", "patrimonio": "",
                                            "estado": "", "quantidade": 1})
        elif atual is not None and campo and not l.endswith(":") and isinstance(atual.get(campo), str):
            atual[campo] = (atual[campo] + " " + l).strip()  # valor longo que quebrou de linha

    # Anexo I: seções 1 e 2, uma lista por ativo ("Ativo N: ...")
    ianexo = next((i for i, l in enumerate(linhas) if l.startswith("ANEXO I") and "II" not in l[:8]), None)
    if ianexo is None:
        termo["avisos"].append("Anexo I (checklist) não encontrado no documento.")
        return termo
    rot_fis = dict((r, k) for k, r in gerador.CHECK_FISICO)
    rot_fun = dict((r, k) for k, r in gerador.CHECK_FUNCIONAL)
    secao, n_ativo, ultimo = None, None, None
    for l in linhas[ianexo + 1:]:
        titulo = _sem_acento(re.sub(r"^\d+\.\s*", "", l))
        if titulo.startswith("condicoes fisicas"):
            secao, n_ativo = "fisico", None; continue
        if titulo.startswith("funcionalidade"):
            secao, n_ativo = "funcional", None; continue
        if titulo.startswith(("acessorios", "seguranca", "registro visual")) or l.startswith("ANEXO II"):
            secao = None; continue
        if secao is None or l.startswith("Item "):
            continue
        m = re.match(r"Ativo (\d+):", l)
        if m:
            n_ativo = int(m.group(1)); continue
        if n_ativo is None and len(termo["ativos"]) == 1:
            n_ativo = 1  # termos antigos: checklist único, sem "Ativo 1:"
        mapa = rot_fis if secao == "fisico" else rot_fun
        rotulo = next((r for r in mapa if l.startswith(r)), None)
        if rotulo and n_ativo and n_ativo <= len(termo["ativos"]):
            st, obs = _status(l[len(rotulo):])
            ultimo = {"status": st or "", "obs": obs}
            termo["ativos"][n_ativo - 1]["checklist"].setdefault(secao, {})[mapa[rotulo]] = ultimo
        elif ultimo is not None and not rotulo:
            ultimo["obs"] = (ultimo["obs"] + " " + l).strip()  # observação longa que quebrou de linha
    return termo


# ---------------------------------------------------------------- comparação
def _ponto(nivel, item, mensagem, entrega="", devolucao=""):
    return {"nivel": nivel, "item": item, "mensagem": mensagem, "entrega": entrega, "devolucao": devolucao}


def _desc_ativo(a):
    return " · ".join(p for p in (a.get("tipo"), a.get("marca_modelo"),
                                  f"Patrimônio/série {a['patrimonio']}" if a.get("patrimonio") else "") if p)


def _status_txt(it):
    if not it:
        return "não informado"
    txt = ROTULO_STATUS.get(it.get("status", ""), it.get("status", ""))
    return f"{txt} ({it['obs']})" if it.get("obs") else txt


def _comparar_estado(item, e, d, pontos):
    ne, nd = _nivel(e), _nivel(d)
    if ne is None or nd is None or nd >= ne:
        return
    queda = ne - nd
    if queda >= 2:
        pontos.append(_ponto("pendencia", item, "Estado de conservação piorou muito (2 níveis ou mais).", e, d))
    else:
        pontos.append(_ponto("atencao", item, "Estado de conservação piorou 1 nível; avaliar se é desgaste natural (Cláusula 7).", e, d))


def _comparar_checklist(item, ce, cd, pontos):
    if not ce or not cd:
        pontos.append(_ponto("atencao", item, "Checklist do Anexo I não encontrado em um dos termos; confira manualmente.",
                             "encontrado" if ce else "não encontrado", "encontrado" if cd else "não encontrado"))
        return
    for grupo, itens, nome_grupo in (("fisico", gerador.CHECK_FISICO, "Condições físicas"),
                                     ("funcional", gerador.CHECK_FUNCIONAL, "Funcionalidade")):
        for chave, rotulo in itens:
            e, d = ce.get(grupo, {}).get(chave), cd.get(grupo, {}).get(chave)
            se, sd = (e or {}).get("status", ""), (d or {}).get("status", "")
            nome = f"{item} › {rotulo}"
            ruim_e, ruim_d = se in ("avaria", "falha"), sd in ("avaria", "falha")
            if not e or not d or not se or not sd:
                if e or d:
                    pontos.append(_ponto("atencao", nome, f"{nome_grupo}: item sem status em um dos termos.",
                                         _status_txt(e), _status_txt(d)))
            elif ruim_d and not ruim_e:
                tipo = "Avaria nova" if sd == "avaria" else "Falha nova"
                pontos.append(_ponto("pendencia", nome, f"{nome_grupo}: {tipo.lower()} na devolução.", _status_txt(e), _status_txt(d)))
            elif ruim_d and ruim_e:
                pontos.append(_ponto("atencao", nome, f"{nome_grupo}: problema já registrado na entrega; confira se não piorou.",
                                     _status_txt(e), _status_txt(d)))
            elif ruim_e and not ruim_d:
                pontos.append(_ponto("info", nome, f"{nome_grupo}: problema da entrega não consta na devolução.",
                                     _status_txt(e), _status_txt(d)))
            elif (se == "na") != (sd == "na"):
                pontos.append(_ponto("atencao", nome, f"{nome_grupo}: “Não se aplica” em só um dos termos.",
                                     _status_txt(e), _status_txt(d)))


def _chave_acessorio(x):
    return (_chave(x.get("nome") or x.get("tipo")), _chave(x.get("patrimonio")))


def comparar(entrega, devolucao):
    """Confronta os dois termos lidos por ler_termo() e devolve o relatório."""
    if entrega["tipo_termo"] != "entrega":
        raise TermoInvalido("O documento enviado como entrega é um termo de DEVOLUÇÃO.")
    if devolucao["tipo_termo"] != "devolucao":
        raise TermoInvalido("O documento enviado como devolução é um termo de ENTREGA.")
    pontos = []
    ce, cd = entrega["colaborador"], devolucao["colaborador"]

    # Colaborador e datas
    if _chave(ce.get("cpf")) != _chave(cd.get("cpf")):
        pontos.append(_ponto("pendencia", "Colaborador", "Os termos são de CPFs diferentes.",
                             f"{ce.get('nome', '')} ({ce.get('cpf', '')})", f"{cd.get('nome', '')} ({cd.get('cpf', '')})"))
    elif _chave(ce.get("nome")) != _chave(cd.get("nome")):
        pontos.append(_ponto("atencao", "Colaborador", "Mesmo CPF, mas o nome está escrito de forma diferente.",
                             ce.get("nome", ""), cd.get("nome", "")))
    if entrega.get("data") and devolucao.get("data") and devolucao["data"] < entrega["data"]:
        pontos.append(_ponto("atencao", "Datas", "A devolução tem data anterior à entrega.", entrega["data"], devolucao["data"]))

    # Ativos: casados pelo número de patrimônio/série
    restantes = list(devolucao["ativos"])
    linhas_ativos = []
    for a in entrega["ativos"]:
        nome = _desc_ativo(a)
        par = next((d for d in restantes if _chave(d["patrimonio"]) and _chave(d["patrimonio"]) == _chave(a["patrimonio"])), None)
        if par is None:  # sem patrimônio igual: tenta mesmo tipo + marca/modelo
            par = next((d for d in restantes if _chave(d["tipo"]) == _chave(a["tipo"])
                        and _chave(d["marca_modelo"]) == _chave(a["marca_modelo"])), None)
        antes = len(pontos)
        if par is None:
            pontos.append(_ponto("pendencia", nome, "Ativo entregue e não devolvido.", "entregue", "não consta"))
        else:
            restantes.remove(par)
            if _chave(par["marca_modelo"]) != _chave(a["marca_modelo"]) or _chave(par["tipo"]) != _chave(a["tipo"]):
                pontos.append(_ponto("atencao", nome, "Tipo ou marca/modelo diferente para o mesmo patrimônio.",
                                     f"{a['tipo']} · {a['marca_modelo']}", f"{par['tipo']} · {par['marca_modelo']}"))
            _comparar_estado(nome, a["estado"], par["estado"], pontos)
            _comparar_checklist(nome, a.get("checklist"), par.get("checklist"), pontos)
        linhas_ativos.append({"item": nome, "entrega": a, "devolucao": par,
                              "situacao": _situacao(pontos[antes:])})
    for d in restantes:
        pontos.append(_ponto("atencao", _desc_ativo(d), "Consta na devolução, mas não no termo de entrega.", "não consta", "devolvido"))
        linhas_ativos.append({"item": _desc_ativo(d), "entrega": None, "devolucao": d, "situacao": "atencao"})

    # Acessórios: casados por nome (+ patrimônio, se houver), somando as quantidades
    def agrupar(lista):
        grupos = {}
        for x in lista:
            g = grupos.setdefault(_chave_acessorio(x), {**x, "quantidade": 0})
            g["quantidade"] += int(x.get("quantidade") or 1)
        return grupos
    ge, gd = agrupar(entrega["acessorios"]), agrupar(devolucao["acessorios"])
    linhas_acess = []
    for k, x in ge.items():
        nome = x["nome"] + (f" (série/patr. {x['patrimonio']})" if x.get("patrimonio") else "")
        d = gd.pop(k, None)
        antes = len(pontos)
        if d is None:
            pontos.append(_ponto("pendencia", nome, "Acessório entregue e não devolvido.", f"{x['quantidade']} un.", "não consta"))
        else:
            if d["quantidade"] < x["quantidade"]:
                falta = x["quantidade"] - d["quantidade"]
                texto = "Falta 1 unidade." if falta == 1 else f"Faltam {falta} unidades."
                pontos.append(_ponto("pendencia", nome, texto, f"{x['quantidade']} un.", f"{d['quantidade']} un."))
            elif d["quantidade"] > x["quantidade"]:
                pontos.append(_ponto("atencao", nome, "Quantidade devolvida maior que a entregue.", f"{x['quantidade']} un.", f"{d['quantidade']} un."))
            _comparar_estado(nome, x.get("estado"), d.get("estado"), pontos)
        linhas_acess.append({"item": nome, "entrega": x, "devolucao": d, "situacao": _situacao(pontos[antes:])})
    for d in gd.values():
        nome = d["nome"]
        pontos.append(_ponto("atencao", nome, "Consta na devolução, mas não no termo de entrega.", "não consta", f"{d['quantidade']} un."))
        linhas_acess.append({"item": nome, "entrega": None, "devolucao": d, "situacao": "atencao"})

    for aviso in entrega["avisos"] + devolucao["avisos"]:
        pontos.append(_ponto("atencao", "Documento", aviso))

    pend = [p for p in pontos if p["nivel"] == "pendencia"]
    return {
        "resultado": "Pendente" if pend else "Liberado",
        "colaborador": {"nome": cd.get("nome") or ce.get("nome", ""), "cpf": cd.get("cpf") or ce.get("cpf", "")},
        "entrega": {k: entrega[k] for k in ("arquivo", "data")},
        "devolucao": {k: devolucao[k] for k in ("arquivo", "data")},
        "contagem": {n: sum(p["nivel"] == n for p in pontos) for n in ("pendencia", "atencao", "info")},
        "pontos": sorted(pontos, key=lambda p: ["pendencia", "atencao", "info"].index(p["nivel"])),
        "ativos": linhas_ativos,
        "acessorios": linhas_acess,
    }


def _situacao(pontos):
    niveis = {p["nivel"] for p in pontos}
    return "pendencia" if "pendencia" in niveis else "atencao" if "atencao" in niveis else "ok"
