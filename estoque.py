"""Estoque de ativos: saldo por modelo, que se ajusta sozinho com entregas e devoluções, e descarte.

Fica em saida/inventario/estoque.json (gravação atômica, com cópia diária em backups/). Cada linha é um
modelo (tipo + marca/modelo) com saldo disponível e estoque ideal; toda mudança vira um movimento com quem,
quando e por quê. Linha sem uso pode ser arquivada (reversível) ou excluída; a exclusão pede motivo e código por
e-mail, vai para o log de auditoria e mantém as movimentações antigas no histórico.

Item sem contagem exata ("Muitos", "Alguns metros") guarda o texto em saldo_texto: mostra o texto no lugar do número
e não gera alerta nem divergência até receber uma contagem. Em uso acompanha entregas e devoluções e pode ser corrigido.

O que mexe no saldo sozinho:
  - Controle de ativos: incluir, trocar e upgrade tiram do estoque; dar baixa pode devolver ao estoque.
  - Termo gerado: entrega tira do estoque e devolução sem avaria põe de volta.
  - Excluir um termo desfaz o que ele moveu.
Termo e Controle costumam registrar a MESMA entrega, em qualquer ordem. Para não contar duas vezes:
item já em posse não sai de novo pelo termo, e o movimento do termo fica "pendente" até o Controle se ligar a ele
(e vice-versa na devolução, por até JANELA_PAREAMENTO_DIAS).
A importação de planilha não mexe no saldo: ela registra o que as pessoas já tinham.

Saldo negativo é permitido nas saídas automáticas: o termo não pode travar por causa do cadastro, e o negativo
mostra a divergência para ser corrigida numa contagem. Item sem linha cadastrada não é controlado.

Alerta: quando o saldo fica abaixo do ideal, avisa por e-mail uma vez e só avisa de novo depois que o saldo
voltar ao ideal. A previsão usa as saídas dos últimos 90 dias.

Descarte: o ativo depreciado e sem uso sai do saldo e fica "aguardando"; ao concluir, registra data, destino
final, onde foi descartado e documentos. Enquanto aguarda, pode ser cancelado (volta ao saldo).
"""

import json
import logging
import math
import os
import re
import shutil
import threading
from datetime import timedelta

import acesso
import gerador
import inventario
import liberacao
from inventario import ErroInventario, _agora, _novo_id, _sem_acento, _txt

log = logging.getLogger(__name__)

JANELA_PREVISAO_DIAS = 90
HORIZONTE_ATENCAO_DIAS = 30
JANELA_PAREAMENTO_DIAS = 90
MAX_QUANTIDADE = 99999

MOV_MANUAIS = {"entrada": "Entrada (compra ou recebimento)", "saida": "Saída avulsa", "ajuste": "Ajuste de contagem"}
ROTULOS_MOV = {**MOV_MANUAIS, "saida": "Saída", "entrada": "Entrada", "ajuste": "Ajuste", "estorno": "Estorno",
               "descarte": "Separado para descarte", "cadastro": "Cadastro", "edicao": "Edição", "arquivo": "Arquivamento",
               "aviso": "Aviso", "exclusao": "Exclusão do cadastro"}
SITUACOES = {"ok": "Em dia", "atencao": "Atenção", "abaixo": "Abaixo do ideal", "zerado": "Zerado",
             "divergente": "Saldo negativo", "arquivado": "Arquivado", "sem_contagem": "Sem contagem exata"}
DESTINOS_RETORNO = {"estoque": "Voltar ao estoque", "descarte": "Separar para descarte (depreciado ou sem uso)",
                    "nenhum": "Não alterar o estoque"}

MOTIVOS_DESCARTE = {"depreciado": "Depreciado e sem uso", "obsoleto": "Obsoleto ou sem suporte",
                    "sem_conserto": "Defeito sem conserto viável", "avariado": "Avariado (perda total)", "outro": "Outro"}
DESTINOS_DESCARTE = {"reciclagem": "Reciclagem (empresa de lixo eletrônico)", "doacao": "Doação", "venda": "Venda",
                     "fornecedor": "Devolução ao fornecedor (logística reversa)",
                     "destruicao": "Destruição certificada", "outro": "Outro"}
SANITIZACAO = {"na": "Não se aplica (sem dados)", "apagamento": "Apagamento seguro dos dados",
               "destruido": "Disco destruído", "retirado": "Disco retirado e guardado", "nao_feito": "Não realizado"}
STATUS_DESCARTE = {"aguardando": "Aguardando descarte", "descartado": "Descartado", "cancelado": "Cancelado"}

ASSINCRONO = True  # os testes desligam para conferir o e-mail na hora
_trava = threading.Lock()


class ErroEstoque(ErroInventario):
    pass


# ---------------------------------------------------------------- leitura e gravação
def _arquivo():
    return os.path.join(inventario.PASTA, "estoque.json")  # acompanha a pasta do inventário (inclusive nos testes)


def ler():
    try:
        with open(_arquivo(), encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        d = {}
    for k in ("linhas", "movimentos", "descartes"):
        d.setdefault(k, [])
    return d


def _gravar(d):
    arq = _arquivo()
    os.makedirs(os.path.dirname(arq), exist_ok=True)
    if os.path.exists(arq):
        pasta = os.path.join(os.path.dirname(arq), "backups")
        os.makedirs(pasta, exist_ok=True)
        bkp = os.path.join(pasta, f"estoque_{gerador.hoje():%Y%m%d}.json")
        if not os.path.exists(bkp):
            shutil.copy2(arq, bkp)
    tmp = arq + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, arq)


# ---------------------------------------------------------------- utilidades
def _chave(texto):
    return re.sub(r"[^A-Z0-9]", "", _sem_acento(texto).upper())


def _chave_linha(l):
    return l["tipo"], _chave(l.get("descricao")), _chave(l.get("marca_modelo"))


def nome_linha(l):
    return " ".join(p for p in (inventario.nome_item(l), l.get("marca_modelo", "")) if p)


def _inteiro(valor, rotulo, minimo=0):
    if isinstance(valor, str) and valor.strip().lstrip("-").isdigit():
        valor = int(valor)
    if not isinstance(valor, int) or isinstance(valor, bool) or not minimo <= valor <= MAX_QUANTIDADE:
        raise ErroEstoque(f"{rotulo} deve ser um número de {minimo} a {MAX_QUANTIDADE}.")
    return valor


def _validar_linha(c):
    if not isinstance(c, dict):
        raise ErroEstoque("Dados inválidos.")
    v = {k: _txt(c, k) for k in ("tipo", "descricao", "marca_modelo")}
    if v["tipo"] not in inventario.TIPOS:
        raise ErroEstoque("Escolha o tipo do ativo.")
    if v["tipo"] == "Outro" and not v["descricao"]:
        raise ErroEstoque("Descreva qual é o item.")
    if v["tipo"] != "Outro":
        v["descricao"] = ""
    if inventario.categoria(v["tipo"]) == "ativo" and not v["marca_modelo"]:
        raise ErroEstoque("Informe a marca/modelo do ativo.")
    v["categoria"] = inventario.categoria(v["tipo"])
    v["grupo"] = _txt(c, "grupo", 60)
    v["ideal"] = _inteiro(c.get("ideal", 0), "O estoque ideal")
    v["em_uso"] = _inteiro(c.get("em_uso") or 0, "A quantidade em uso")
    v["saldo_texto"] = _txt(c, "saldo_texto", 40)
    v["local"] = _txt(c, "local")
    v["obs"] = _txt(c, "obs", 300)
    return v


def _achar_linha_id(d, linha_id):
    if not inventario.RE_ID_ITEM.match(linha_id or ""):
        raise ErroEstoque("Item de estoque não encontrado.")
    l = next((x for x in d["linhas"] if x["id"] == linha_id), None)
    if not l:
        raise ErroEstoque("Item de estoque não encontrado. Recarregue a página.")
    return l


def _achar_linha(d, item):
    """Linha do estoque de um item entregue: mesmo modelo, senão a linha genérica do tipo, senão a única do tipo."""
    tipo = item.get("tipo")
    do_tipo = [l for l in d["linhas"] if l.get("ativo", True) and l["tipo"] == tipo
               and (tipo != "Outro" or _chave(l.get("descricao")) == _chave(item.get("descricao")))]
    modelo = _chave(item.get("marca_modelo"))
    exata = next((l for l in do_tipo if _chave(l.get("marca_modelo")) == modelo), None)
    if exata:
        return exata
    generica = next((l for l in do_tipo if not _chave(l.get("marca_modelo"))), None)
    if generica:
        return generica
    return do_tipo[0] if not modelo and len(do_tipo) == 1 else None


def _menos_em_uso(l, qtd):
    l["em_uso"] = max(0, l.get("em_uso", 0) - qtd)


def _mov(d, l, delta, tipo, motivo, por, **extra):
    l["saldo"] += delta
    origem = extra.get("origem", "")
    if tipo in ("saida", "entrada", "estorno") and (origem == "posse" or origem.startswith("termo:")):
        _menos_em_uso(l, delta)  # o que sai do estoque por entrega passa a estar em uso, e vice-versa
    m = {"id": _novo_id(), "linha": l["id"], "produto": nome_linha(l), "em": _agora(), "por": por, "tipo": tipo,
         "qtd": delta, "saldo": l["saldo"], "motivo": motivo, "origem": "manual", **extra}
    d["movimentos"].append(m)
    return m


def _estornar(d, m, por, motivo):
    l = next((x for x in d["linhas"] if x["id"] == m["linha"]), None)
    if not l:
        return None
    m.update(estornado=True, pendente=False)
    _mov(d, l, -m["qtd"], "estorno", motivo, por, origem=m.get("origem", "manual"), estorno_de=m["id"])
    return l


def _pendente(d, linha_id, email, tipo, prefixo, qtd, patrimonio=""):
    """Movimento recente do outro canal (termo ou Controle) esperando ser ligado a este registro."""
    limite = (gerador.hoje() - timedelta(days=JANELA_PAREAMENTO_DIAS)).isoformat()
    pat = inventario._chave_patrimonio(patrimonio)
    for m in reversed(d["movimentos"]):
        if m["em"][:10] < limite:
            return None
        outro = inventario._chave_patrimonio(m.get("patrimonio"))
        if pat and outro and pat != outro:  # mesmo modelo, mas é outro equipamento
            continue
        if m.get("pendente") and not m.get("estornado") and m["linha"] == linha_id and m["tipo"] == tipo \
                and (m.get("email") or "").lower() == (email or "").lower() \
                and m.get("origem", "").startswith(prefixo) and abs(m["qtd"]) == qtd:
            return m
    return None


# ---------------------------------------------------------------- análise e alertas
def _analise(l, movimentos):
    limite = (gerador.hoje() - timedelta(days=JANELA_PREVISAO_DIAS)).isoformat()
    consumo = sum(-m["qtd"] for m in movimentos if m["linha"] == l["id"] and m["tipo"] == "saida"
                  and not m.get("estornado") and m["em"][:10] >= limite)
    ritmo = consumo / JANELA_PREVISAO_DIAS if consumo >= 2 else 0
    saldo, ideal = l["saldo"], l.get("ideal", 0)
    dias_zerar = int(saldo / ritmo) if ritmo and saldo > 0 else None
    dias_ideal = int((saldo - ideal + 1) / ritmo) if ritmo and ideal > 0 and saldo >= ideal else None
    if not l.get("ativo", True):
        situacao = "arquivado"
    elif l.get("saldo_texto"):
        situacao = "sem_contagem"
    elif saldo < 0:
        situacao = "divergente"
    elif ideal > 0 and saldo < ideal:
        situacao = "zerado" if saldo == 0 else "abaixo"
    elif dias_ideal is not None and dias_ideal <= HORIZONTE_ATENCAO_DIAS:
        situacao = "atencao"
    else:
        situacao = "ok"
    sugestao = 0
    if ideal > 0 and situacao in ("divergente", "zerado", "abaixo", "atencao"):
        sugestao = max(0, ideal - saldo) + math.ceil(ritmo * HORIZONTE_ATENCAO_DIAS)
    return {"situacao": situacao, "situacao_rotulo": SITUACOES[situacao], "consumo_90d": consumo,
            "dias_zerar": dias_zerar, "dias_ideal": dias_ideal, "sugestao": sugestao}


def _avaliar_alerta(d, l):
    """Devolve os dados do e-mail quando o saldo acaba de ficar abaixo do ideal; volta a armar ao recuperar."""
    if not l.get("ativo", True) or l.get("saldo_texto") or l.get("ideal", 0) <= 0 or l["saldo"] >= l["ideal"]:
        l["alerta_em"] = ""
        return None
    if l.get("alerta_em"):
        return None
    l["alerta_em"] = _agora()
    return {**l, **_analise(l, d["movimentos"])}


def _fechar(d, linhas):
    avisar = [a for a in (_avaliar_alerta(d, l) for l in {l["id"]: l for l in linhas if l}.values()) if a]
    _gravar(d)
    return avisar


def destinatarios():
    """ESTOQUE_ALERTA_EMAILS no .env (separados por vírgula) ou, sem ela, todos os usuários do sistema."""
    lista = [e.strip().lower() for e in os.environ.get("ESTOQUE_ALERTA_EMAILS", "").split(",") if e.strip()]
    return lista or list(acesso.USUARIOS)


def _enviar_alertas(alertas):
    for a in alertas:
        nome = nome_linha(a)
        previsao = f"\nNos últimos {JANELA_PREVISAO_DIAS} dias saíram {a['consumo_90d']} unidade(s)." if a["consumo_90d"] else ""
        texto = (f"O estoque de {nome} está abaixo do ideal.\n\nSaldo disponível: {a['saldo']}\nEstoque ideal: {a['ideal']}\n"
                 f"Sugestão de reposição: {a['sugestao']} unidade(s).{previsao}\n\n"
                 "Veja os detalhes na tela Estoque do Sistema de Termos.\n\nSistema de Termos · Empresa")
        enviados = 0
        for para in destinatarios():
            try:
                liberacao.enviar_email(para, f"Estoque abaixo do ideal: {nome} ({a['saldo']} de {a['ideal']})", texto)
                enviados += 1
            except Exception:  # sem e-mail o alerta continua na tela; tenta de novo no próximo movimento
                log.exception("Falha ao enviar o alerta de estoque para %s", para)
        if not enviados:
            with _trava:
                d = ler()
                l = next((x for x in d["linhas"] if x["id"] == a["id"]), None)
                if l:
                    l["alerta_em"] = ""
                    _gravar(d)


def _disparar(alertas):
    if not alertas:
        return
    if ASSINCRONO:
        threading.Thread(target=_enviar_alertas, args=(alertas,), daemon=True).start()
    else:
        _enviar_alertas(alertas)


def contar_alertas():
    """Quantos itens pedem reposição (selo no menu)."""
    try:
        return sum(1 for l in ler()["linhas"] if l.get("ativo", True) and not l.get("saldo_texto")
                   and (l["saldo"] < 0 or (l.get("ideal", 0) > 0 and l["saldo"] < l["ideal"])))
    except (OSError, ValueError, KeyError):
        return 0


# ---------------------------------------------------------------- tela
def visao():
    d = ler()
    linhas = [{**l, "nome": nome_linha(l), **_analise(l, d["movimentos"])} for l in d["linhas"]]
    ordem = {"divergente": 0, "zerado": 1, "abaixo": 2, "atencao": 3, "ok": 4, "sem_contagem": 4, "arquivado": 5}
    linhas.sort(key=lambda l: (ordem[l["situacao"]], _sem_acento(l.get("grupo") or "~"), _sem_acento(l["nome"])))
    limite = (gerador.hoje() - timedelta(days=365)).isoformat()
    descartes = [{**x, "nome": nome_linha(x), "status_rotulo": STATUS_DESCARTE[x["status"]],
                  "motivo_rotulo": MOTIVOS_DESCARTE.get(x["motivo"], x["motivo"]),
                  "destino_rotulo": DESTINOS_DESCARTE.get((x.get("final") or {}).get("destino"), ""),
                  "sanitizacao_rotulo": SANITIZACAO.get((x.get("final") or {}).get("sanitizacao"), "")}
                 for x in reversed(d["descartes"])]
    ativos = [l for l in linhas if l["situacao"] != "arquivado"]
    return {"linhas": linhas, "descartes": descartes,
            "movimentos": [{**m, "tipo_rotulo": ROTULOS_MOV.get(m["tipo"], m["tipo"])} for m in reversed(d["movimentos"][-300:])],
            "resumo": {"modelos": len(ativos), "unidades": sum(max(l["saldo"], 0) for l in ativos),
                       "abaixo": sum(l["situacao"] in ("divergente", "zerado", "abaixo") for l in ativos),
                       "atencao": sum(l["situacao"] == "atencao" for l in ativos),
                       "aguardando": sum(x["quantidade"] for x in d["descartes"] if x["status"] == "aguardando"),
                       "descartados_12m": sum(x["quantidade"] for x in d["descartes"] if x["status"] == "descartado"
                                              and x["final"]["data"] >= limite)}}


# ---------------------------------------------------------------- cadastro e movimento manual
def criar(c, por):
    v = _validar_linha(c)
    saldo = _inteiro(c.get("saldo", 0), "O saldo inicial")
    with _trava:
        d = ler()
        existente = next((l for l in d["linhas"] if _chave_linha(l) == _chave_linha(v)), None)
        if existente:
            situacao = "" if existente.get("ativo", True) else " (arquivado: reative-o)"
            raise ErroEstoque(f"{nome_linha(existente)} já está cadastrado{situacao}. Use “Movimentar” para dar entrada.")
        l = {**v, "id": _novo_id(), "saldo": 0, "ativo": True, "alerta_em": "", "criado_em": _agora(), "criado_por": por}
        d["linhas"].append(l)
        if saldo:
            _mov(d, l, saldo, "entrada", "Saldo inicial no cadastro", por)
        else:
            _mov(d, l, 0, "cadastro", "Item cadastrado no estoque", por)
        avisar = _fechar(d, [l])
    _disparar(avisar)
    return l


def editar(linha_id, c, por):
    v = _validar_linha(c)
    with _trava:
        d = ler()
        l = _achar_linha_id(d, linha_id)
        if any(x["id"] != linha_id and _chave_linha(x) == _chave_linha(v) for x in d["linhas"]):
            raise ErroEstoque("Já existe outro cadastro com este tipo e marca/modelo.")
        mudou = [f"{k}: “{l.get(k, '')}” → “{v[k]}”"
                 for k in ("tipo", "descricao", "marca_modelo", "grupo", "ideal", "em_uso", "saldo_texto", "local", "obs")
                 if str(l.get(k, "")) != str(v[k])]
        novo = c.get("saldo")
        corrigir = None if novo in (None, "") or str(novo).strip() == str(l["saldo"]) else _inteiro(novo, "A quantidade em estoque")
        if not mudou and corrigir is None:
            return l
        l.update(v)
        if mudou:
            _mov(d, l, 0, "edicao", "; ".join(mudou), por)
        if corrigir is not None:
            _mov(d, l, corrigir - l["saldo"], "ajuste", "Quantidade corrigida no cadastro", por)
        avisar = _fechar(d, [l])
    _disparar(avisar)
    return l


def movimentar(linha_id, c, por):
    tipo = _txt(c, "tipo", 20)
    if tipo not in MOV_MANUAIS:
        raise ErroEstoque("Escolha o tipo de movimentação.")
    motivo = _txt(c, "motivo", 300)
    if tipo != "entrada" and not motivo:
        raise ErroEstoque("Descreva o motivo da movimentação.")
    quantidade = _inteiro(c.get("quantidade"), "O saldo contado" if tipo == "ajuste" else "A quantidade",
                          0 if tipo == "ajuste" else 1)
    with _trava:
        d = ler()
        l = _achar_linha_id(d, linha_id)
        if not l.get("ativo", True):
            raise ErroEstoque("Item arquivado. Reative-o antes de movimentar.")
        sem_contagem = bool(l.get("saldo_texto"))
        if tipo == "saida" and quantidade > l["saldo"] and not sem_contagem:
            raise ErroEstoque(f"Só há {l['saldo']} unidade(s) disponível(is).")
        delta = {"entrada": quantidade, "saida": -quantidade, "ajuste": quantidade - l["saldo"]}[tipo]
        if not delta and not sem_contagem:
            raise ErroEstoque("O saldo contado é igual ao saldo atual: nada a ajustar.")
        if tipo == "ajuste":
            l["saldo_texto"] = ""  # agora há contagem
        _mov(d, l, delta, tipo, motivo or "Entrada no estoque", por)
        avisar = _fechar(d, [l])
    _disparar(avisar)
    return l


def arquivar(linha_id, ativo, por):
    with _trava:
        d = ler()
        l = _achar_linha_id(d, linha_id)
        if l.get("ativo", True) == bool(ativo):
            return l
        l["ativo"] = bool(ativo)
        _mov(d, l, 0, "arquivo", "Item reativado" if ativo else "Item arquivado", por)
        avisar = _fechar(d, [l])
    _disparar(avisar)
    return l


def _conferir_exclusao(d, l):
    if any(x["status"] == "aguardando" and x.get("linha_id") == l["id"] for x in d["descartes"]):
        raise ErroEstoque("Há unidades deste item aguardando descarte: conclua ou cancele o descarte antes de excluir.")


def para_excluir(linha_id):
    """Dados do item a excluir, ou ErroEstoque se a exclusão não for permitida."""
    d = ler()
    l = _achar_linha_id(d, linha_id)
    _conferir_exclusao(d, l)
    return {**l, "nome": nome_linha(l)}


def excluir(linha_id, motivo, por):
    """Tira o item do cadastro. As movimentações ficam no histórico, com o registro da exclusão."""
    with _trava:
        d = ler()
        l = _achar_linha_id(d, linha_id)
        _conferir_exclusao(d, l)
        _mov(d, l, 0, "exclusao", motivo, por)
        d["linhas"].remove(l)
        _gravar(d)


# ---------------------------------------------------------------- integração com o Controle de ativos
def entrega_posse(item, email, colaborador, por):
    """Item que passou à posse do colaborador: sai do estoque, a não ser que um termo já tenha tirado."""
    qtd = int(item.get("quantidade") or 1)
    with _trava:
        d = ler()
        l = _achar_linha(d, item)
        if not l:
            return
        m = _pendente(d, l["id"], email, "saida", "termo:", qtd, item.get("patrimonio"))
        if m:
            m.update(pendente=False, item_id=item["id"])
            _gravar(d)
            return
        _mov(d, l, -qtd, "saida", f"Entregue a {colaborador}", por, origem="posse", email=email,
             colaborador=colaborador, item_id=item["id"], patrimonio=item.get("patrimonio", ""))
        avisar = _fechar(d, [l])
    _disparar(avisar)


def retorno_posse(item, destino, email, colaborador, por, obs=""):
    """Item que saiu da posse: volta ao estoque, é separado para descarte ou não mexe em nada."""
    if destino not in ("estoque", "descarte"):
        return
    qtd = int(item.get("quantidade") or 1)
    with _trava:
        d = ler()
        l = _achar_linha(d, item)
        tocadas = []
        m = _pendente(d, l["id"], email, "entrada", "termo:", qtd, item.get("patrimonio")) if l else None
        if destino == "estoque":
            if not l:
                return
            if m:
                m.update(pendente=False, item_id=item.get("id", ""))
            else:
                _mov(d, l, qtd, "entrada", f"Devolvido por {colaborador}", por, origem="posse", email=email,
                     colaborador=colaborador, item_id=item.get("id", ""), pendente=True, patrimonio=item.get("patrimonio", ""))
            tocadas.append(l)
        else:
            if m:  # o termo de devolução já tinha posto no saldo, mas o item não está aproveitável
                tocadas.append(_estornar(d, m, por, "Devolução separada para descarte"))
            if l:
                _menos_em_uso(l, qtd)
            d["descartes"].append(_novo_descarte(item, qtd, "depreciado", obs or "Separado na baixa do item", "colaborador",
                                                 colaborador, "", por))
        avisar = _fechar(d, tocadas)
    _disparar(avisar)


def estornar_item(item_id, por, motivo):
    """Lançamento por engano: o que saiu do estoque por causa deste item volta."""
    with _trava:
        d = ler()
        tocadas = [_estornar(d, m, por, motivo) for m in d["movimentos"]
                   if m.get("item_id") == item_id and m["tipo"] == "saida" and not m.get("estornado")]
        if not tocadas:
            return
        avisar = _fechar(d, tocadas)
    _disparar(avisar)


def item_editado(antes, depois, item_id, email, colaborador, por):
    """Correção de modelo ou quantidade de um item em posse: refaz a saída no modelo certo."""
    chave = lambda i: (i.get("tipo"), _chave(i.get("descricao")), _chave(i.get("marca_modelo")), int(i.get("quantidade") or 1))
    if chave(antes) == chave(depois):
        return
    with _trava:
        d = ler()
        saidas = [m for m in d["movimentos"] if m.get("item_id") == item_id and m["tipo"] == "saida" and not m.get("estornado")]
        if not saidas:
            return
        tocadas = [_estornar(d, m, por, "Item em posse corrigido") for m in saidas]
        l = _achar_linha(d, depois)
        if l:
            _mov(d, l, -int(depois.get("quantidade") or 1), "saida", f"Entregue a {colaborador} (cadastro corrigido)", por,
                 origem="posse", email=email, colaborador=colaborador, item_id=item_id)
            tocadas.append(l)
        avisar = _fechar(d, tocadas)
    _disparar(avisar)


# ---------------------------------------------------------------- integração com os termos
def _tirar_da_posse(restantes, it):
    for p in restantes:
        pat_a, pat_b = inventario._chave_patrimonio(p.get("patrimonio")), inventario._chave_patrimonio(it.get("patrimonio"))
        mesmo_tipo = p.get("tipo") == it.get("tipo") and _chave(p.get("marca_modelo")) == _chave(it.get("marca_modelo"))
        if (pat_a and pat_a == pat_b) or (mesmo_tipo and (not pat_a or not pat_b or pat_a == pat_b)):
            restantes.remove(p)
            return p
    return None


def _com_problema(it):
    ck = it.get("checklist") or {}
    return any(v.get("status") in ("avaria", "falha") for g in ("fisico", "funcional") for v in (ck.get(g) or {}).values())


def registrar_termo(base, dados, email, posse, por):
    """Ajusta o saldo por um termo recém-gerado. Termo de entrega de item já em posse não tira de novo."""
    origem, tipo = f"termo:{base}", dados.get("tipo_termo") or "entrega"
    colaborador = dados["colaborador"]["nome"]
    with _trava:
        d = ler()
        if not d["linhas"]:
            return
        tocadas, restantes = [], list(posse)
        for it in list(dados.get("ativos") or []) + list(dados.get("acessorios") or []):
            l = _achar_linha(d, it)
            if not l:
                continue
            qtd = int(it.get("quantidade") or 1)
            if tipo == "entrega":
                if not _tirar_da_posse(restantes, it):
                    _mov(d, l, -qtd, "saida", f"Termo de entrega de {colaborador}", por, origem=origem, email=email,
                         colaborador=colaborador, pendente=True, patrimonio=it.get("patrimonio", ""))
                    tocadas.append(l)
            elif _com_problema(it):
                _mov(d, l, 0, "aviso", f"Devolvido por {colaborador} com avaria ou falha: não voltou ao saldo. Confira o item.",
                     por, origem=origem, email=email, colaborador=colaborador)
                _menos_em_uso(l, qtd)
                tocadas.append(l)
            else:
                m = _pendente(d, l["id"], email, "entrada", "posse", qtd, it.get("patrimonio"))
                if m:
                    m.update(pendente=False, termo=base)
                else:
                    _mov(d, l, qtd, "entrada", f"Termo de devolução de {colaborador}", por, origem=origem, email=email,
                         colaborador=colaborador, pendente=True, patrimonio=it.get("patrimonio", ""))
                    tocadas.append(l)
        if not tocadas and not any(m.get("termo") == base for m in d["movimentos"]):
            return
        avisar = _fechar(d, tocadas)
    _disparar(avisar)


def estornar_termo(base, por, motivo):
    """Termo excluído: desfaz o que ele moveu. Devolve os itens que não voltaram (já ligados a uma posse)."""
    origem, mantidos = f"termo:{base}", []
    with _trava:
        d = ler()
        tocadas = []
        for m in list(d["movimentos"]):
            if m.get("origem") != origem or m["tipo"] not in ("saida", "entrada") or m.get("estornado"):
                continue
            if m.get("item_id"):
                mantidos.append(m["produto"])
                continue
            tocadas.append(_estornar(d, m, por, motivo))
        if not tocadas:
            return mantidos
        avisar = _fechar(d, tocadas)
    _disparar(avisar)
    return mantidos


# ---------------------------------------------------------------- descarte
def _novo_descarte(base, qtd, motivo, detalhe, origem, colaborador, linha_id, por):
    return {"id": _novo_id(), "status": "aguardando", "tipo": base.get("tipo", ""), "descricao": base.get("descricao", ""),
            "marca_modelo": base.get("marca_modelo", ""), "patrimonio": base.get("patrimonio", ""), "quantidade": qtd,
            "motivo": motivo, "detalhe": detalhe, "origem": origem, "colaborador": colaborador, "linha_id": linha_id,
            "registrado_em": _agora(), "registrado_por": por, "final": None,
            "historico": [{"em": _agora(), "por": por, "texto": "Separado para descarte"}]}


def _validar_final(c):
    destino = _txt(c, "destino", 30)
    if destino not in DESTINOS_DESCARTE:
        raise ErroEstoque("Escolha o destino final do ativo.")
    local = _txt(c, "local_descarte", 200)
    if not local:
        raise ErroEstoque("Informe onde o ativo foi descartado (empresa, instituição ou endereço).")
    sanitizacao = _txt(c, "sanitizacao", 30)
    if sanitizacao and sanitizacao not in SANITIZACAO:
        raise ErroEstoque("Opção de apagamento de dados inválida.")
    return {"data": inventario._data(_txt(c, "data_descarte", 10), "a data do descarte", obrigatoria=True),
            "destino": destino, "local": local, "documento_empresa": _txt(c, "documento_empresa", 40),
            "documento": _txt(c, "documento", 120), "responsavel": _txt(c, "responsavel", 120),
            "sanitizacao": sanitizacao, "obs": _txt(c, "obs_descarte", 500)}


def _achar_descarte(d, descarte_id):
    if not inventario.RE_ID_ITEM.match(descarte_id or ""):
        raise ErroEstoque("Registro de descarte não encontrado.")
    x = next((r for r in d["descartes"] if r["id"] == descarte_id), None)
    if not x:
        raise ErroEstoque("Registro de descarte não encontrado. Recarregue a página.")
    return x


def registrar_descarte(c, por):
    """Separa um ativo para descarte. Com linha_id sai do saldo; sem ela é um item que já estava fora do estoque."""
    if not isinstance(c, dict):
        raise ErroEstoque("Dados inválidos.")
    motivo = _txt(c, "motivo", 30)
    if motivo not in MOTIVOS_DESCARTE:
        raise ErroEstoque("Escolha por que o ativo vai ser descartado.")
    detalhe = _txt(c, "detalhe", 500)
    if motivo == "outro" and not detalhe:
        raise ErroEstoque("Descreva o motivo do descarte.")
    quantidade = _inteiro(c.get("quantidade", 1), "A quantidade", 1)
    final = _validar_final(c) if c.get("ja_descartado") is True else None
    linha_id = _txt(c, "linha_id", 20)
    with _trava:
        d = ler()
        if linha_id:
            l = _achar_linha_id(d, linha_id)
            if quantidade > l["saldo"]:
                raise ErroEstoque(f"Só há {l['saldo']} unidade(s) disponível(is) de {nome_linha(l)}.")
            base, origem = {**l, "patrimonio": _txt(c, "patrimonio", 60)}, "estoque"
        else:
            l, origem = None, "avulso"
            base = {k: _txt(c, k) for k in ("tipo", "descricao", "marca_modelo", "patrimonio")}
            if base["tipo"] not in inventario.TIPOS:
                raise ErroEstoque("Escolha o tipo do ativo.")
            if base["tipo"] == "Outro" and not base["descricao"]:
                raise ErroEstoque("Descreva qual é o item.")
        x = _novo_descarte(base, quantidade, motivo, detalhe, origem, "", linha_id, por)
        x["data_aquisicao"] = inventario._data(_txt(c, "data_aquisicao", 10), "a data de aquisição")
        x["valor_residual"] = _txt(c, "valor_residual", 30)
        if final:
            x.update(status="descartado", final={**final, "registrado_em": _agora(), "registrado_por": por})
            x["historico"].append({"em": _agora(), "por": por, "texto": "Descarte concluído no mesmo registro"})
        d["descartes"].append(x)
        if l:
            _mov(d, l, -quantidade, "descarte", f"{MOTIVOS_DESCARTE[motivo]}. {detalhe}".strip(), por, origem=f"descarte:{x['id']}")
        avisar = _fechar(d, [l])
    _disparar(avisar)
    return x


def concluir_descarte(descarte_id, c, por):
    """Registra (ou corrige) o destino final. Um descarte concluído não volta atrás; só os dados são corrigidos."""
    if not isinstance(c, dict):
        raise ErroEstoque("Dados inválidos.")
    final = _validar_final(c)
    with _trava:
        d = ler()
        x = _achar_descarte(d, descarte_id)
        if x["status"] == "cancelado":
            raise ErroEstoque("Este descarte foi cancelado.")
        texto = "Dados do descarte corrigidos" if x["status"] == "descartado" else "Descarte concluído"
        x.update(status="descartado", final={**final, "registrado_em": _agora(), "registrado_por": por})
        x["historico"].append({"em": _agora(), "por": por, "texto": texto})
        _gravar(d)
    return x


def cancelar_descarte(descarte_id, motivo, por):
    motivo = (motivo or "").strip()[:300]
    if not motivo:
        raise ErroEstoque("Descreva por que o descarte foi cancelado.")
    with _trava:
        d = ler()
        x = _achar_descarte(d, descarte_id)
        if x["status"] != "aguardando":
            raise ErroEstoque("Só é possível cancelar um descarte que ainda está aguardando.")
        x["status"] = "cancelado"
        x["historico"].append({"em": _agora(), "por": por, "texto": f"Cancelado: {motivo}"})
        tocadas = []
        l = next((r for r in d["linhas"] if r["id"] == x.get("linha_id")), None)
        if l:
            _mov(d, l, x["quantidade"], "estorno", f"Descarte cancelado: {motivo}", por, origem=f"descarte:{x['id']}")
            tocadas.append(l)
        avisar = _fechar(d, tocadas)
    _disparar(avisar)
    return x


# ---------------------------------------------------------------- planilhas
def exportar_csv(o):
    d = ler()
    if o == "movimentos":
        return inventario._csv([[m["em"], ROTULOS_MOV.get(m["tipo"], m["tipo"]), m["produto"], m["qtd"], m["saldo"], m.get("motivo", ""),
                                 m.get("colaborador", ""), m.get("origem", ""), "sim" if m.get("estornado") else "", m["por"]]
                                for m in d["movimentos"]],
                               ["Quando", "Tipo", "Item", "Quantidade", "Saldo após", "Motivo", "Colaborador", "Origem", "Estornado", "Por"])
    if o == "descartes":
        linhas = []
        for x in d["descartes"]:
            f = x.get("final") or {}
            linhas.append([STATUS_DESCARTE[x["status"]], nome_linha(x), x.get("patrimonio", ""), x["quantidade"],
                           MOTIVOS_DESCARTE.get(x["motivo"], x["motivo"]), x.get("detalhe", ""), x.get("data_aquisicao", ""),
                           x.get("valor_residual", ""), f.get("data", ""), DESTINOS_DESCARTE.get(f.get("destino"), ""), f.get("local", ""),
                           f.get("documento_empresa", ""), f.get("documento", ""), f.get("responsavel", ""),
                           SANITIZACAO.get(f.get("sanitizacao"), ""), f.get("obs", ""), x["registrado_em"], x["registrado_por"]])
        return inventario._csv(linhas, ["Status", "Item", "Patrimônio/série", "Quantidade", "Motivo", "Detalhe", "Aquisição", "Valor residual",
                                        "Data do descarte", "Destino final", "Onde foi descartado", "CNPJ/CPF do destino", "Documento",
                                        "Responsável", "Apagamento de dados", "Observações", "Registrado em", "Registrado por"])
    return inventario._csv([[l.get("grupo", ""), nome_linha(l), l.get("saldo_texto") or l["saldo"], l.get("em_uso", 0), l.get("ideal", 0),
                             SITUACOES[_analise(l, d["movimentos"])["situacao"]], l.get("local", ""), l.get("obs", "")] for l in d["linhas"]],
                           ["Categoria", "Item", "Saldo", "Em uso", "Estoque ideal", "Situação", "Local", "Observações"])
