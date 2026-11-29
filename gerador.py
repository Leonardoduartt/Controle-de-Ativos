"""Preenche o modelo Word do Termo de Responsabilidade e converte para PDF.

O modelo original (modelo/termo_responsabilidade.docx) NÃO é alterado: cada
geração abre uma cópia em memória, insere os valores ao lado dos rótulos
existentes ("Nome:", "CPF:", "Equipamento:" ...) e salva um novo arquivo.

Partes preenchidas:
  - COLABORADOR (A): dados pessoais;
  - Cláusula 1.1: um bloco por ativo ("Equipamento: ...") e por acessório ("Acessório: ...");
  - Anexo I (checklist de entrega), seção por seção, na ordem do modelo:
      1. Condições físicas, 2. Funcionalidade -> uma lista por ativo
      3. Acessórios entregues                -> montada a partir dos acessórios
      4. Segurança e configuração, 5. Registro visual -> uma lista por ativo
  - Anexo II (só se houver fotos): as fotos do registro visual;
  - data do preenchimento ("Cidade - UF, ...").
"""

import base64
import copy
import io
import os
import shutil
import subprocess
import tempfile
from datetime import date, datetime
from zoneinfo import ZoneInfo

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Twips
from docx.text.paragraph import Paragraph

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODELO = os.path.join(BASE_DIR, "modelo", "termo_responsabilidade.docx")
FUSO = ZoneInfo("America/Sao_Paulo")

MESES = [
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
]

# ---------- Listas usadas pelo formulário e pela validação ----------
TIPOS_ATIVO = ["Notebook", "Desktop", "Monitor"]
# Sugestões do campo Marca/Modelo por tipo de ativo (o campo continua aceitando outro texto)
MODELOS = {
    "Notebook": ["ASUS X515J", "DELL G15 5530", "DELL Inspiron 15 3520", "DELL Inspiron 15 3525", "DELL Inspiron 15 3530",
                 "LENOVO Ideapad 3 15ITL6", "LENOVO V14 G3 82UN", "LENOVO V15 G4", "LENOVO V15 G5 IRL"],
    "Monitor": ['ACER 18,5" G185H', 'AOC 19,5" E2050SWN', 'AOC 21,5" 22B35HM23/57', 'ASUS 23" VG236',
                'DELL 22" E2222HS', 'LG 18,5" Flatron E1940S', 'LG 18,5" Flatron E1950T',
                'LG 18,5" Flatron W1943C-PF', 'LG 19,5" 20MK400H', 'LG 19,5" Flatron 20M37AA-B', 'LG 27" 27UL500-W'],
}
ACESSORIOS = ["Carregador", "Cabo de energia", "Mouse", "Teclado", "Kit Mouse e Teclado",
              "Headset", "Adaptador VGA", "HUB USB", "Outro"]
ESTADOS = ["Novo (Lacrado)", "Excelente (ou \"Como Novo\")", "Bom", "Recondicionado"]

# Itens do Anexo I, com o texto exato do modelo.
CHECK_FISICO = [
    ("estrutura", "Estrutura (carcaça)"),
    ("tela", "Tela/Display"),
    ("teclado", "Teclado/Controles"),
    ("portas", "Portas/Conectores"),
    ("bateria", "Bateria"),
    ("camera", "Câmera/Microfone"),
]
CHECK_FUNCIONAL = [
    ("liga", "Liga/desliga corretamente"),
    ("so", "Sistema operacional"),
    ("rede", "Acesso à rede"),
    ("softwares", "Softwares corporativos"),
    ("performance", "Performance geral"),
]
CHECK_SEGURANCA = [
    ("senha", "Senha inicial definida"),
    ("acesso", "Acesso corporativo configurado"),
    ("antivirus", "Antivírus ativo"),
    ("criptografia", "Criptografia ativa (quando aplicável)"),
    ("backup", "Backup/configuração padrão aplicada"),
]
STATUS_FISICO = ["ok", "avaria", "na"]
STATUS_FUNCIONAL = ["ok", "falha", "na"]

# Linhas fixas da seção "3. Acessórios entregues" e quais acessórios cada uma cobre.
# O que não se encaixa vai para a linha "Outros".
LINHAS_ACESSORIOS = [
    ("Carregador", {"Carregador"}),
    ("Cabo de energia", {"Cabo de energia"}),
    ("Mouse", {"Mouse", "Kit Mouse e Teclado"}),
    ("Teclado", {"Teclado", "Kit Mouse e Teclado"}),
]

# Checklist sugerido para cada tipo de ativo (o formulário aplica ao escolher o tipo).
_TODOS_OK_FIS = {k: "ok" for k, _ in CHECK_FISICO}
_TODOS_OK_FUN = {k: "ok" for k, _ in CHECK_FUNCIONAL}
_SEG_PADRAO = {k: k != "criptografia" for k, _ in CHECK_SEGURANCA}  # igual ao modelo
PADROES_CHECKLIST = {
    "Notebook": {"fisico": _TODOS_OK_FIS, "funcional": _TODOS_OK_FUN,
                 "seguranca": {"na": False, "itens": _SEG_PADRAO}},
    "Desktop": {"fisico": {**_TODOS_OK_FIS, "tela": "na", "teclado": "na", "bateria": "na", "camera": "na"},
                "funcional": _TODOS_OK_FUN, "seguranca": {"na": False, "itens": _SEG_PADRAO}},
    "Monitor": {"fisico": {**_TODOS_OK_FIS, "bateria": "na", "camera": "na"},
                "funcional": {**{k: "na" for k, _ in CHECK_FUNCIONAL}, "liga": "ok"},
                "seguranca": {"na": True, "itens": {k: False for k, _ in CHECK_SEGURANCA}}},
}

# Entrega x devolução: o termo é o mesmo; na devolução só trocamos as palavras
# que falam da entrega (item 1.1, estado de conservação, Anexo I e item 9.1).
TIPOS_TERMO = {
    "entrega": {
        "rotulo": "Entrega de ativos",
        "arquivo": "Termo_Responsabilidade",
        "estado": "Estado de conservação no momento da entrega",
        "trocas": [],
        "objeto": None,  # mantém o texto do modelo
    },
    "devolucao": {
        "rotulo": "Devolução de ativos",
        "arquivo": "Termo_Devolucao",
        "estado": "Estado de conservação no momento da devolução",
        "trocas": [
            ("CHECKLIST DE ENTREGA DO EQUIPAMENTO", "CHECKLIST DE DEVOLUÇÃO DO EQUIPAMENTO"),
            ("ACESSÓRIOS ENTREGUES", "ACESSÓRIOS DEVOLVIDOS"),
            ("Entregue", "Devolvido"),
            ("comprobatório da entrega do equipamento", "comprobatório da devolução do equipamento"),
        ],
        "objeto": "O presente termo tem por objeto a devolução, pelo (a) COLABORADOR (A) à EMPRESA, "
                  "do (s) seguinte (s) equipamento (s): ",
    },
}

UFS = ["AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG", "PA", "PB",
       "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO"]


def montar_endereco(c):
    """'Rua X, Nº 10, Apto 2, Centro, Cidade - UF' (mesmo estilo do endereço da EMPRESA no modelo)."""
    partes = [c.get("logradouro", ""), f"Nº {c['numero']}" if c.get("numero") else "",
              c.get("complemento", ""), c.get("bairro", "")]
    cidade = " - ".join(p for p in (c.get("cidade", ""), c.get("uf", "")) if p)
    return ", ".join(p for p in partes + [cidade] if p)


# Rótulos da seção "COLABORADOR (A)" no modelo -> chave do formulário.
# O e-mail NÃO aparece aqui de propósito: ele não vai para o documento.
CAMPOS_COLABORADOR = [
    ("Nome", "nome"),
    ("CPF", "cpf"),
    ("RG", "rg"),
    ("Telefone", "telefone"),
    ("CEP", "cep"),
    ("Endereço", "endereco"),
    ("Data Início na empresa", "data_inicio"),
]

# Rótulos dos blocos de equipamento do modelo (usados só para localizá-los).
ROTULOS_BLOCO_MODELO = {"Equipamento", "Marca/Modelo", "Número de patrimônio ou série",
                        "Acessórios", "Estado de conservação no momento da entrega"}


def hoje():
    return datetime.now(FUSO).date()


def data_br(valor):
    """'2026-10-09' -> '09/10/2026'."""
    if isinstance(valor, date):
        return valor.strftime("%d/%m/%Y")
    return datetime.strptime(valor, "%Y-%m-%d").strftime("%d/%m/%Y")


def nome_acessorio(a):
    """'Outro' usa a descrição digitada (ex.: 'Webcam')."""
    return (a.get("descricao") or "").strip() if a.get("tipo") == "Outro" else a.get("tipo", "")


def titulo_ativo(n, a):
    partes = [a.get("tipo", ""), a.get("marca_modelo", "")]
    if a.get("patrimonio"):
        partes.append(f"Patrimônio/série {a['patrimonio']}")
    return f"Ativo {n}: " + " · ".join(p for p in partes if p)


def _rotulo(paragrafo):
    """Texto antes dos dois-pontos, sem espaços (ex.: 'Nome')."""
    return paragrafo.text.split(":", 1)[0].strip()


def _remover_quebras_finais(p):
    """Tira <w:br/> do fim do parágrafo e devolve se havia alguma."""
    havia = False
    for r in list(p._p.findall(qn("w:r"))):
        if r.find(qn("w:br")) is not None and not "".join(t.text or "" for t in r.findall(qn("w:t"))):
            r.getparent().remove(r)
            havia = True
    return havia


def _preencher(p, valor, quebra_final=False):
    """Mantém o rótulo em negrito e acrescenta o valor em texto normal."""
    _remover_quebras_finais(p)
    # normaliza o fim do rótulo para exatamente ": "
    ultimo = None
    for run in p.runs:
        if run.text:
            ultimo = run
    if ultimo is not None:
        ultimo.text = ultimo.text.rstrip()
        if not ultimo.text.endswith(":"):
            ultimo.text += ":"
        ultimo.text += " "
    if valor:
        novo = p.add_run(str(valor))
        novo.bold = False
    if quebra_final:
        p.add_run().add_break()


def _rpr_texto(p_elem):
    """Formatação (fonte, tamanho) do primeiro trecho com texto do parágrafo."""
    for r in p_elem.iter(qn("w:r")):
        if "".join(t.text or "" for t in r.findall(qn("w:t"))).strip():
            rpr = r.find(qn("w:rPr"))
            if rpr is not None:
                rpr = copy.deepcopy(rpr)
                for tag in ("w:b", "w:bCs", "w:highlight"):
                    for e in rpr.findall(qn(tag)):
                        rpr.remove(e)
            return rpr
    return None


def _par(modelo, partes):
    """Novo parágrafo com o mesmo estilo/recuos/tabulações de `modelo`.

    partes = [(texto, negrito), ...]; "\\t" no texto vira tabulação do Word.
    """
    novo = copy.deepcopy(modelo._p)
    for filho in list(novo):
        if filho.tag != qn("w:pPr"):
            novo.remove(filho)
    rpr = _rpr_texto(modelo._p)
    par = Paragraph(novo, modelo._parent)
    for texto, negrito in partes:
        r = par.add_run(texto)
        if rpr is not None:
            r._r.insert(0, copy.deepcopy(rpr))
        r.bold = negrito
    return par


# Colunas do checklist (em twips, a partir da margem esquerda): Item, Status, Observações.
# No modelo cada linha tem tabulações centralizadas diferentes, o que desalinha o texto
# preenchido; aqui todas as linhas usam as mesmas colunas, e uma observação longa
# continua na coluna "Observações" (recuo deslocado).
COLUNAS_CHECKLIST = (720, 3900, 5800)
# A arte do rodapé faz parte da imagem de fundo (no cabeçalho), então a margem
# inferior do modelo (1,27 cm) deixa o texto passar por cima dela. ~3,7 cm a evita.
MARGEM_INFERIOR = 2100
# A logo (canto superior direito) também faz parte dessa imagem e desce até ~3,96 cm do
# topo; com ~4,2 cm, mesmo as linhas de largura total começam abaixo dela.
MARGEM_SUPERIOR = 2400


def _colunas(p_elem):
    """Aplica as colunas fixas do checklist ao parágrafo."""
    ppr = p_elem.find(qn("w:pPr"))
    if ppr is None:
        ppr = OxmlElement("w:pPr")
        p_elem.insert(0, ppr)
    for tag in ("w:tabs", "w:ind", "w:jc"):
        for e in ppr.findall(qn(tag)):
            ppr.remove(e)
    tabs = OxmlElement("w:tabs")
    for pos in COLUNAS_CHECKLIST:
        t = OxmlElement("w:tab")
        t.set(qn("w:val"), "left")
        t.set(qn("w:pos"), str(pos))
        tabs.append(t)
    ind = OxmlElement("w:ind")
    ind.set(qn("w:left"), str(COLUNAS_CHECKLIST[-1]))
    ind.set(qn("w:hanging"), str(COLUNAS_CHECKLIST[-1]))
    # ordem exigida pelo esquema do Word: pStyle, keepNext..., numPr, ..., tabs, ..., spacing, ind, ..., jc
    antes = ppr.find(qn("w:spacing"))
    (antes.addprevious(tabs) if antes is not None else ppr.append(tabs))
    (antes.addnext(ind) if antes is not None else ppr.append(ind))


def _inserir_depois(ponto, pars):
    """Insere os parágrafos em sequência logo depois do elemento `ponto`."""
    for p in pars:
        ponto.addnext(p._p)
        ponto = p._p
    return ponto


def _seguintes_ate(inicio_el, parar):
    """Elementos <w:p> depois de `inicio_el` até (sem incluir) o primeiro em que parar(el) é True."""
    lista, el = [], inicio_el.getnext()
    while el is not None and el.tag == qn("w:p") and not parar(el):
        lista.append(el)
        el = el.getnext()
    return lista


def _texto(el):
    return "".join(t.text or "" for t in el.iter(qn("w:t"))).strip()


def _vazio(el):
    return el.tag == qn("w:p") and not _texto(el) and el.find(".//" + qn("w:drawing")) is None \
        and el.find(".//" + qn("w:sectPr")) is None


# ---------- Textos de status no formato do modelo ----------
def _st_fisico(s):
    return {"ok": "(x) OK ( ) Avaria", "avaria": "( ) OK (x) Avaria"}.get(s, "( ) OK ( ) Avaria")


def _st_funcional(chave, s):
    if chave == "liga":
        return {"ok": "(x) Sim ( ) Não", "falha": "( ) Sim (x) Não"}.get(s, "( ) Sim ( ) Não")
    return {"ok": "(x) OK ( ) Falha", "falha": "( ) OK (x) Falha"}.get(s, "( ) OK ( ) Falha")


def _obs(item):
    obs = (item.get("obs") or "").strip()
    if item.get("status") == "na":
        return "Não se aplica" + (f"; {obs}" if obs else "")
    return obs


def _marca(v):
    return "(x)" if v else "( )"


def decodificar_imagem(data_url):
    """'data:image/jpeg;base64,...' -> bytes."""
    return base64.b64decode(data_url.split(",", 1)[1], validate=True)


# Parágrafos do modelo em que o texto justificado passa da margem direita no PDF.
SEM_JUSTIFICAR = ("Cooperar com o setor de Tecnologia", "Nos termos do artigo 462", "A apuração deverá considerar",
                  "Dolo: conduta intencional")


def _corrigir_modelo(doc):
    """Acertos no documento gerado: marca-texto amarelo, CNPJ incompleto e linhas fora da margem."""
    for parte in (doc.element.body, doc.part.numbering_part.element):  # números e marcadores ficam na numeração
        for shd in list(parte.iter(qn("w:shd"))):
            if (shd.get(qn("w:fill")) or "").upper() == "FFFF00":
                shd.getparent().remove(shd)
    for p in doc.paragraphs:
        texto = p.text.strip()
        if texto == "CNPJ: 00.000.000/":  # o número completo é o da assinatura, no fim do modelo
            p.runs[-1].text = "/0002-02"
        elif texto.startswith(SEM_JUSTIFICAR):
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT


def _trocar_textos(doc, trocas):
    """Troca trechos do modelo (cada trecho está inteiro dentro de um único <w:t>)."""
    for antigo, novo in trocas:
        for t in doc.element.body.iter(qn("w:t")):
            if t.text and antigo in t.text:
                t.text = t.text.replace(antigo, novo)


def _trocar_objeto(doc, texto):
    """Reescreve o texto do item 1.1 mantendo o número "1.1." e a tabulação."""
    p = next(p for p in doc.paragraphs if "O presente termo tem por objeto" in p.text)
    inicio = next(i for i, r in enumerate(p.runs) if "O presente termo" in r.text)
    p.runs[inicio].text = texto
    for r in p.runs[inicio + 1:]:
        r.text = ""


def _blocos_clausula(ativos, acessorios, rotulo_estado="Estado de conservação no momento da entrega"):
    """Linhas (rótulo, valor) de cada bloco da Cláusula 1.1."""
    blocos = []
    for a in ativos:
        linhas = [("Equipamento", a["tipo"]), ("Marca/Modelo", a["marca_modelo"])]
        if a.get("patrimonio"):
            linhas.append(("Número de patrimônio ou série", a["patrimonio"]))
        linhas.append((rotulo_estado, a["estado"]))
        blocos.append(linhas)
    for x in acessorios:
        linhas = [("Acessório", nome_acessorio(x))]
        if x.get("marca_modelo"):
            linhas.append(("Marca/Modelo", x["marca_modelo"]))
        if x.get("patrimonio"):
            linhas.append(("Número de patrimônio ou série", x["patrimonio"]))
        if int(x.get("quantidade") or 1) > 1:
            linhas.append(("Quantidade", str(int(x["quantidade"]))))
        linhas.append((rotulo_estado, x["estado"]))
        blocos.append(linhas)
    return blocos


def _descricao_acessorio(x):
    """Texto da coluna Observações da seção 3 (ex.: 'Logitech M90, série 123, 2 un.')."""
    partes = []
    if x.get("tipo") not in {t for _, ts in LINHAS_ACESSORIOS for t in ts} or x.get("tipo") == "Kit Mouse e Teclado":
        partes.append(nome_acessorio(x))
    partes += [x.get("marca_modelo", "").strip()]
    if x.get("patrimonio"):
        partes.append(f"série/patr. {x['patrimonio']}")
    if int(x.get("quantidade") or 1) > 1:
        partes.append(f"{int(x['quantidade'])} un.")
    if (x.get("obs") or "").strip():
        partes.append(x["obs"].strip())
    return ", ".join(p for p in partes if p)


def _preencher_anexo(doc, ativos, acessorios):
    """Monta o Anexo I a partir do checklist de cada ativo e da lista de acessórios."""
    corpo = list(doc.element.body.iterchildren())
    inicio = next(i for i, el in enumerate(corpo) if _texto(el).startswith("ANEXO I"))
    titulo_anexo = Paragraph(corpo[inicio], doc._body)
    # As linhas em branco antes do anexo só serviam para empurrá-lo à próxima página.
    el = corpo[inicio].getprevious()
    while el is not None and _vazio(el):
        anterior = el.getprevious()
        el.getparent().remove(el)
        el = anterior
    titulo_anexo.paragraph_format.page_break_before = True

    def achar(prefixo):
        for el in corpo[inicio:]:
            if el.tag == qn("w:p") and _texto(el).upper().lstrip("0123456789. ").startswith(prefixo):
                return el
        raise ValueError(f"Seção '{prefixo}' não encontrada no Anexo I do modelo.")

    h_fis, h_fun, h_ace = achar("CONDIÇÕES FÍSICAS"), achar("FUNCIONALIDADE"), achar("ACESSÓRIOS")
    h_seg, h_vis = achar("SEGURANÇA E CONFIGURAÇÃO"), achar("REGISTRO VISUAL")
    titulos = {h_fis, h_fun, h_ace, h_seg, h_vis}
    secao = lambda h: _seguintes_ate(h, lambda el: el in titulos or (h is h_vis and _vazio(el)))
    linhas_fis, linhas_fun, linhas_ace = secao(h_fis), secao(h_fun), secao(h_ace)
    linhas_seg, linhas_vis = secao(h_seg), secao(h_vis)

    # No modelo, "SEGURANÇA" está sem número e "5. REGISTRO VISUAL" tem o número digitado.
    # Usamos a mesma numeração automática das seções 1 a 3 para ficar 1, 2, 3, 4, 5.
    for h in (h_seg, h_vis):
        antigo = h.find(qn("w:pPr"))
        if antigo is not None:
            h.remove(antigo)
        h.insert(0, copy.deepcopy(h_ace.find(qn("w:pPr"))))
        p = Paragraph(h, doc._body)
        nome = "SEGURANÇA E CONFIGURAÇÃO" if h is h_seg else "REGISTRO VISUAL"
        for i, r in enumerate(p.runs):
            r.text = nome if i == 0 else ""

    for el in (linhas_fis[0], linhas_fis[1], linhas_fun[0], linhas_fun[1], linhas_ace[0], linhas_ace[1]):
        _colunas(el)  # cabeçalhos "Item / Status / Observações" e moldes das linhas
    cab_fis = Paragraph(linhas_fis[0], doc._body)     # "Item  Status  Observações"
    m_fis = Paragraph(linhas_fis[1], doc._body)       # linha de item (tabulações)
    m_fun = Paragraph(linhas_fun[1], doc._body)
    m_ace = Paragraph(linhas_ace[1], doc._body)
    m_lista = Paragraph(linhas_seg[0], doc._body)     # item com marcador
    subtitulo = lambda texto: _par(cab_fis, [("\t" + texto, True)])
    nada = "Não se aplica: nenhum equipamento entregue neste termo (somente acessórios)."

    # 1. Condições físicas e 2. Funcionalidade
    for linhas, modelo, itens, fmt in (
        (linhas_fis, m_fis, CHECK_FISICO, lambda k, it: _st_fisico(it.get("status"))),
        (linhas_fun, m_fun, CHECK_FUNCIONAL, lambda k, it: _st_funcional(k, it.get("status"))),
    ):
        novos = []
        for n, a in enumerate(ativos, 1):
            grupo = a["checklist"]["fisico" if itens is CHECK_FISICO else "funcional"]
            novos.append(subtitulo(titulo_ativo(n, a)))
            for chave, rotulo in itens:
                it = grupo.get(chave, {})
                novos.append(_par(modelo, [(f"\t{rotulo} \t{fmt(chave, it)} \t{_obs(it)}", False)]))
        if not ativos:
            novos = [_par(modelo, [("\t" + nada, False)])]
        _inserir_depois(linhas[0], novos)
        # sem ativos, o cabeçalho "Item / Status / Observações" também sai
        for el in (linhas if not ativos else linhas[1:]):
            el.getparent().remove(el)

    # 3. Acessórios entregues (linhas fixas do modelo + "Outros")
    novos = []
    usados = set()
    for rotulo, tipos in LINHAS_ACESSORIOS:
        itens = [x for x in acessorios if x["tipo"] in tipos]
        usados.update(id(x) for x in itens)
        texto = "; ".join(d for d in (_descricao_acessorio(x) for x in itens) if d)
        status = "(x) Sim ( ) Não" if itens else "( ) Sim (x) Não"
        novos.append(_par(m_ace, [(f"\t{rotulo} \t{status} \t{texto}", False)]))
    outros = [x for x in acessorios if id(x) not in usados]
    texto = "; ".join(_descricao_acessorio(x) for x in outros)
    novos.append(_par(m_ace, [(f"\tOutros \t{'(x) Sim ( ) Não' if outros else '( ) Sim (x) Não'} \t{texto}", False)]))
    _inserir_depois(linhas_ace[0], novos)
    for el in linhas_ace[1:]:
        el.getparent().remove(el)

    # 4. Segurança e configuração
    novos = []
    for n, a in enumerate(ativos, 1):
        seg = a["checklist"]["seguranca"]
        novos.append(subtitulo(titulo_ativo(n, a)))
        if seg.get("na"):
            novos.append(_par(m_lista, [("Não se aplica a este equipamento.", False)]))
        else:
            for chave, rotulo in CHECK_SEGURANCA:
                novos.append(_par(m_lista, [(f"{_marca(seg['itens'].get(chave))} {rotulo}", False)]))
    if not ativos:
        novos = [_par(m_lista, [(nada, False)])]
    _inserir_depois(h_seg, novos)
    for el in linhas_seg:
        el.getparent().remove(el)

    # 5. Registro visual (marcado automaticamente conforme as fotos enviadas)
    novos = []
    for n, a in enumerate(ativos, 1):
        neq, nse = len(a.get("fotos_equipamento", [])), len(a.get("fotos_serie", []))
        novos.append(subtitulo(titulo_ativo(n, a)))
        novos.append(_par(m_lista, [(f"{_marca(neq)} Fotos do equipamento anexadas"
                                     + (f" ({neq}, ver Anexo II)" if neq else ""), False)]))
        novos.append(_par(m_lista, [(f"{_marca(nse)} Fotos do número de série anexadas"
                                     + (f" ({nse}, ver Anexo II)" if nse else ""), False)]))
    for n, x in enumerate(acessorios or [], 1):  # acessórios só aparecem aqui se tiverem fotos
        neq, nse = len(x.get("fotos_equipamento") or []), len(x.get("fotos_serie") or [])
        if not (neq or nse):
            continue
        novos.append(subtitulo(titulo_acessorio(n, x)))
        novos.append(_par(m_lista, [(f"{_marca(neq)} Fotos do acessório anexadas"
                                     + (f" ({neq}, ver Anexo II)" if neq else ""), False)]))
        novos.append(_par(m_lista, [(f"{_marca(nse)} Fotos do número de série anexadas"
                                     + (f" ({nse}, ver Anexo II)" if nse else ""), False)]))
    if not novos:
        novos = [_par(m_lista, [(nada, False)])]
    ultimo = _inserir_depois(h_vis, novos)
    for el in linhas_vis:
        el.getparent().remove(el)

    # Linhas em branco do fim do modelo geravam uma página vazia no final.
    el = ultimo.getnext()
    while el is not None and el.tag == qn("w:p"):
        proximo = el.getnext()
        if _vazio(el):
            el.getparent().remove(el)
        el = proximo

    _anexo_fotos(doc, ativos, acessorios, titulo_anexo, cab_fis)


def titulo_acessorio(n, x):
    partes = [nome_acessorio(x), x.get("marca_modelo", "")]
    if x.get("patrimonio"):
        partes.append(f"Patrimônio/série {x['patrimonio']}")
    return f"Acessório {n}: " + " · ".join(p for p in partes if p)


def _anexo_fotos(doc, ativos, acessorios, titulo_anexo, cab):
    """Anexo II: fotos do equipamento e do número de série, por ativo e por acessório."""
    itens = ([(titulo_ativo(n, a), a, "Fotos do equipamento") for n, a in enumerate(ativos, 1)]
             + [(titulo_acessorio(n, x), x, "Fotos do acessório") for n, x in enumerate(acessorios or [], 1)])
    itens = [i for i in itens if i[1].get("fotos_equipamento") or i[1].get("fotos_serie")]
    if not itens:
        return
    fim = doc.element.body.find(qn("w:sectPr"))
    adicionar = lambda par: fim.addprevious(par._p) or par

    t = adicionar(_par(titulo_anexo, [("ANEXO II – REGISTRO VISUAL DOS EQUIPAMENTOS", True)]))
    t.paragraph_format.page_break_before = True
    for titulo, a, rotulo_eq in itens:
        adicionar(_par(cab, [(titulo, True)]))
        for rotulo, chave in ((rotulo_eq, "fotos_equipamento"),
                              ("Fotos do número de série", "fotos_serie")):
            fotos = a.get(chave) or []
            if not fotos:
                continue
            adicionar(_par(cab, [(rotulo + ":", False)]))
            for i in range(0, len(fotos), 2):  # duas fotos por linha
                par = adicionar(_par(cab, []))
                for j, foto in enumerate(fotos[i:i + 2]):
                    if j:
                        par.add_run("   ")
                    par.add_run().add_picture(io.BytesIO(decodificar_imagem(foto)), width=Cm(7.5))


def preencher_docx(dados, destino_docx, data_preenchimento=None):
    """Gera o .docx preenchido.

    dados = {
      "colaborador": {nome, cpf, rg, telefone, cep, endereco, data_inicio (AAAA-MM-DD)},
      "ativos": [{tipo, marca_modelo, patrimonio, estado,
                  checklist: {fisico: {item: {status, obs}}, funcional: {...},
                              seguranca: {na, itens: {item: bool}}},
                  fotos_equipamento: [data URL], fotos_serie: [data URL]}, ...],
      "acessorios": [{tipo, descricao, marca_modelo, patrimonio, quantidade, estado, obs}, ...]
    }
    """
    doc = Document(MODELO)
    _corrigir_modelo(doc)
    textos = TIPOS_TERMO[dados.get("tipo_termo") or "entrega"]
    # trocas feitas antes de preencher, para nunca alterar o que a pessoa digitou
    if textos["objeto"]:
        _trocar_objeto(doc, textos["objeto"])
    _trocar_textos(doc, textos["trocas"])
    paragrafos = doc.paragraphs
    col = dict(dados["colaborador"])
    if not col.get("endereco"):
        col["endereco"] = montar_endereco(col)
    ativos = dados.get("ativos") or []
    acessorios = dados.get("acessorios") or []
    if not (ativos or acessorios):
        raise ValueError("Informe ao menos um ativo ou acessório.")

    # 1) Seção do colaborador: só procura depois do título "COLABORADOR (A)",
    #    porque "Telefone" e "Endereço" também existem no bloco da EMPRESA.
    inicio = next(i for i, p in enumerate(paragrafos) if p.text.strip().startswith("COLABORADOR"))
    pendentes = dict(CAMPOS_COLABORADOR)
    for p in paragrafos[inicio + 1:]:
        rot = _rotulo(p)
        if rot in pendentes:
            chave = pendentes.pop(rot)
            valor = col.get(chave, "")
            if chave == "data_inicio" and valor:
                valor = data_br(valor)
            _preencher(p, valor)
        if not pendentes:
            break
    if pendentes:
        raise ValueError(f"Rótulos não encontrados no modelo: {list(pendentes)}")

    # 2) Cláusula 1.1: o modelo traz 2 blocos de exemplo. Usamos a primeira linha
    #    como molde e geramos um bloco por ativo e um por acessório.
    primeiro = next(i for i, p in enumerate(paragrafos) if _rotulo(p) == "Equipamento")
    blocos_modelo = []
    i = primeiro
    while i < len(paragrafos) and _rotulo(paragrafos[i]) in ROTULOS_BLOCO_MODELO:
        blocos_modelo.append(paragrafos[i])
        i += 1
    molde = blocos_modelo[0]
    ancora = molde._p
    blocos = _blocos_clausula(ativos, acessorios, textos["estado"])
    for n, linhas in enumerate(blocos):
        for k, (rotulo, valor) in enumerate(linhas):
            par = _par(molde, [(f"{rotulo}: ", True), (str(valor), False)])
            if k == len(linhas) - 1 and n < len(blocos) - 1:
                par.add_run().add_break()  # linha em branco entre os blocos, como no modelo
            ancora.addprevious(par._p)

    # O modelo usa linhas em branco para empurrar a "CLÁUSULA 2" para a página 2.
    # Como o número de itens varia, trocamos essas linhas por uma quebra de página
    # fixa antes da cláusula, mantendo o layout estável com qualquer quantidade.
    seguinte = blocos_modelo[-1]._p.getnext()
    while seguinte is not None and seguinte.tag == qn("w:p"):
        par = Paragraph(seguinte, blocos_modelo[0]._parent)
        proximo = seguinte.getnext()
        if par.text.strip().startswith("CLÁUSULA 2"):
            par.paragraph_format.page_break_before = True
            break
        if _vazio(seguinte):
            seguinte.getparent().remove(seguinte)
        seguinte = proximo
    for p in blocos_modelo:
        p._p.getparent().remove(p._p)

    # 3) Anexo I (checklist) e Anexo II (fotos)
    _preencher_anexo(doc, ativos, acessorios)
    for secao in doc.sections:
        secao.top_margin = Twips(MARGEM_SUPERIOR)
        secao.bottom_margin = Twips(MARGEM_INFERIOR)

    # 4) Data do preenchimento, no local exato do modelo: "Cidade - UF, DD de mês de AAAA."
    d = data_preenchimento or hoje()
    p = next((p for p in doc.paragraphs if p.text.strip().startswith("Cidade - UF,")), None)
    if p is None:
        raise ValueError("Linha de data ('Cidade - UF, ...') não encontrada no modelo.")
    runs = p.runs
    if len(runs) == 5 and runs[1].text.strip().isdigit():
        runs[1].text = f"{d.day:02d}"
        runs[3].text = MESES[d.month - 1]
        runs[4].text = f" de {d.year}. "
    else:  # modelo editado: reescreve a linha no primeiro run
        runs[0].text = f"Cidade - UF, {d.day:02d} de {MESES[d.month - 1]} de {d.year}. "
        for r in runs[1:]:
            r.text = ""

    doc.save(destino_docx)
    return destino_docx


def _soffice():
    candidatos = [
        os.environ.get("SOFFICE_PATH"),
        shutil.which("soffice"),
        shutil.which("libreoffice"),
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
    ]
    for c in candidatos:
        if c and os.path.exists(c):
            return c
    raise RuntimeError(
        "LibreOffice não encontrado. Instale-o ou defina SOFFICE_PATH com o caminho do soffice."
    )


def docx_para_pdf(caminho_docx, pasta_saida):
    """Converte com LibreOffice em modo headless (perfil isolado por chamada)."""
    with tempfile.TemporaryDirectory() as perfil:
        perfil_url = "file:///" + perfil.replace("\\", "/").lstrip("/")
        try:
            subprocess.run(
                [_soffice(), f"-env:UserInstallation={perfil_url}", "--headless",
                 "--convert-to", "pdf", "--outdir", pasta_saida, caminho_docx],
                check=True, capture_output=True, timeout=120,
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError("O LibreOffice demorou demais para converter o termo.") from None
        except subprocess.CalledProcessError as e:
            detalhe = (e.stderr or e.stdout or b"").decode(errors="replace").strip()
            raise RuntimeError(f"O LibreOffice falhou ao converter o termo. {detalhe}".strip()) from None
    pdf = os.path.join(pasta_saida, os.path.splitext(os.path.basename(caminho_docx))[0] + ".pdf")
    if not os.path.exists(pdf):
        raise RuntimeError("A conversão para PDF não gerou o arquivo esperado.")
    return pdf
