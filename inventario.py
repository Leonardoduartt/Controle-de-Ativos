"""Controle de ativos por colaborador: o que cada um tem em posse, trocas, baixas e nota de cuidado.

Tudo fica em saida/inventario/inventario.json (gravação atômica) e, uma vez por dia, uma cópia vai
para saida/inventario/backups/ antes da primeira alteração. Cada colaborador é identificado pelo id
da conta no Microsoft 365; nome e e-mail ficam guardados para quem já saiu da empresa.

Nada é apagado: o item que sai (troca, upgrade, devolução ou lançamento por engano) vai para "baixados" com
o motivo, e toda alteração gera um evento com quem fez, quando e o quê (auditoria da migração das planilhas).
Termos assinados fora do sistema podem ser anexados (saida/inventario/anexos/) e contam como assinados.

Nota de cuidado (0 a 10): começa em 10 e perde pontos pelas trocas cujo motivo é responsabilidade do
colaborador (mau uso, dano, perda...). Trocas por fim da vida útil, defeito ou decisão da empresa não
pesam. Duas ou mais trocas com culpa do mesmo tipo de ativo em 12 meses tiram 1 ponto extra por
reincidência. A nota também sobe: a perda vale inteira por 12 meses e some aos poucos até os 24, e
pontos positivos (vistoria aprovada, devolução bem conservada...) devolvem pontos, até o máximo de 10.
"""

import csv
import io
import json
import os
import re
import secrets
import shutil
import threading
import unicodedata
from datetime import date, datetime, timedelta

import gerador

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PASTA = os.path.join(BASE_DIR, "saida", "inventario")
ARQUIVO = os.path.join(PASTA, "inventario.json")
RE_ID_ITEM = re.compile(r"^[0-9a-f]{12}$")

# Motivos de troca, agrupados. "peso" = pontos tirados da nota; "culpa" = responsabilidade do colaborador.
GRUPOS_MOTIVO = [
    ("colaborador", "Responsabilidade do colaborador"),
    ("ciclo", "Desgaste e ciclo de vida"),
    ("empresa", "Decisão da empresa"),
]
MOTIVOS = {
    "mau_uso": {"grupo": "colaborador", "rotulo": "Mau uso ou negligência", "peso": 3.0,
                "ajuda": "Uso fora do padrão: equipamento maltratado, transportado sem cuidado, sujeira, adesivos…"},
    "dano_acidental": {"grupo": "colaborador", "rotulo": "Dano acidental (queda, líquido, impacto)", "peso": 1.5,
                       "ajuda": "Acidente pontual, sem descuido recorrente."},
    "perda": {"grupo": "colaborador", "rotulo": "Perda ou extravio", "peso": 3.5,
              "ajuda": "O colaborador não sabe onde está o equipamento."},
    "furto": {"grupo": "colaborador", "rotulo": "Furto ou roubo (com boletim de ocorrência)", "peso": 0.5,
              "ajuda": "Peso baixo: só conta como alerta. Guarde o número do B.O. na descrição."},
    "vida_util": {"grupo": "ciclo", "rotulo": "Fim da vida útil", "peso": 0,
                  "ajuda": "Equipamento antigo, lento ou sem suporte/atualização."},
    "desgaste": {"grupo": "ciclo", "rotulo": "Desgaste natural de uso", "peso": 0,
                 "ajuda": "Bateria viciada, teclas gastas, dobradiça frouxa pelo tempo de uso."},
    "defeito": {"grupo": "ciclo", "rotulo": "Defeito de fábrica ou garantia", "peso": 0,
                "ajuda": "Falha de hardware sem relação com o uso."},
    "upgrade": {"grupo": "empresa", "rotulo": "Upgrade por necessidade da função", "peso": 0,
                "ajuda": "A função passou a exigir um equipamento melhor."},
    "padronizacao": {"grupo": "empresa", "rotulo": "Padronização ou renovação do parque", "peso": 0,
                     "ajuda": "Troca planejada de vários equipamentos."},
    "mudanca_funcao": {"grupo": "empresa", "rotulo": "Mudança de função, setor ou modalidade", "peso": 0,
                       "ajuda": "Ex.: passou para home office e trocou desktop por notebook."},
}
PESO_REINCIDENCIA = 1.0
PESO_INTEGRAL_DIAS, PRAZO_PENALIDADE_DIAS = 365, 730  # perda inteira por 12 meses; some aos 24

# Pontos positivos: fazem a nota subir (recuperam pontos perdidos; a nota nunca passa de 10).
# Valem por 12 meses; "limite_ano" = quantos do mesmo tipo contam nesse período (evita inflar a nota).
BONUS_VALIDADE_DIAS = 365
BONUS = {
    "vistoria_ok": {"rotulo": "Vistoria aprovada", "pontos": 0.5, "limite_ano": 2,
                    "ajuda": "O TI conferiu os equipamentos: limpos, completos e sem avarias."},
    "devolucao_conservada": {"rotulo": "Devolução bem conservada", "pontos": 1.0, "limite_ano": 2,
                             "ajuda": "Devolveu o equipamento em bom estado (lançado também pela baixa)."},
    "aviso_preventivo": {"rotulo": "Avisou o problema cedo", "pontos": 0.5, "limite_ano": 2,
                         "ajuda": "Abriu chamado logo no início do defeito e evitou um dano maior."},
    "orientacao": {"rotulo": "Orientação de boas práticas", "pontos": 0.5, "limite_ano": 1,
                   "ajuda": "Participou da orientação de cuidado e uso dos equipamentos."},
    "cuidado_exemplar": {"rotulo": "Cuidado exemplar", "pontos": 1.0, "limite_ano": 1,
                         "ajuda": "Reconhecimento do TI ou do gestor pelo cuidado com os equipamentos."},
}

# Saída de um item sem troca
BAIXAS = {
    "devolvido": "Devolvido à empresa",
    "engano": "Lançado por engano (corrigir cadastro)",
}
SITUACOES = {
    "normal": "Normal",
    "sem_ativos": "Não usa ativos da empresa",
    "equipamento_proprio": "PJ – usa equipamento próprio (pessoal)",
    "ignorado": "Não é colaborador (conta de serviço, sala, caixa compartilhada…)",
}
# Situações sem ativo da empresa em posse: não geram pendência de itens nem de termo.
SEM_ATIVOS = {"sem_ativos", "equipamento_proprio"}
FAIXAS = [(9, "Excelente", "otimo"), (7, "Bom", "bom"), (5, "Atenção", "atencao"), (0, "Crítico", "critico")]

# Upgrade: melhoria entregue ao colaborador. Componentes (sem "tipo") mudam a configuração do notebook/desktop;
# periféricos (com "tipo") entram como item novo e podem substituir itens que ele já tem ("substitui").
# Upgrade nunca afeta a nota de cuidado.
COMPUTADORES = ("Notebook", "Desktop")
UPGRADES = {
    "ram": {"rotulo": "Memória RAM", "icone": "🧠", "ajuda": "Mais memória ou troca dos pentes."},
    "ssd": {"rotulo": "SSD (armazenamento)", "icone": "💾", "ajuda": "SSD novo ou maior (inclui troca de HD por SSD)."},
    "gpu": {"rotulo": "Placa de vídeo", "icone": "🎮", "ajuda": "Placa de vídeo dedicada nova ou melhor."},
    "monitor": {"rotulo": "Monitor", "icone": "🖵", "ajuda": "Monitor maior, melhor ou adicional.",
                "tipo": "Monitor", "substitui": ["Monitor"]},
    "kit": {"rotulo": "Kit mouse e teclado", "icone": "⌨️", "ajuda": "Kit novo (pode substituir mouse e teclado avulsos).",
            "tipo": "Kit Mouse e Teclado", "substitui": ["Kit Mouse e Teclado", "Mouse", "Teclado"]},
    "mouse": {"rotulo": "Mouse", "icone": "🖱️", "ajuda": "Mouse melhor, sem fio ou ergonômico.",
              "tipo": "Mouse", "substitui": ["Mouse", "Kit Mouse e Teclado"]},
    "teclado": {"rotulo": "Teclado", "icone": "⌨️", "ajuda": "Teclado melhor, sem fio ou ergonômico.",
                "tipo": "Teclado", "substitui": ["Teclado", "Kit Mouse e Teclado"]},
    "headset": {"rotulo": "Headset", "icone": "🎧", "ajuda": "Headset com microfone melhor ou com cancelamento de ruído.",
                "tipo": "Headset", "substitui": ["Headset"]},
}
RAM_CAPACIDADES = ["8 GB", "16 GB", "32 GB", "64 GB"]
RAM_TIPOS = ["DDR3", "DDR4", "DDR5"]
SSD_CAPACIDADES = ["120/128 GB", "240/256 GB", "480/512 GB", "960 GB/1 TB", "2 TB"]
SSD_INTERFACES = ["SATA 2,5\"", "M.2 SATA", "M.2 NVMe"]
GPU_MEMORIAS = ["2 GB", "4 GB", "6 GB", "8 GB", "12 GB", "16 GB"]
# Sugestões do campo Marca/Modelo do upgrade (o campo continua aceitando outro texto). Somam-se as já usadas.
MARCAS_COMPONENTE = {
    "ram": ["ADATA", "Asgard", "Corsair", "Corsair Vengeance", "Crucial", "Dell", "G.Skill", "HP", "HyperX", "Husky",
            "Kingston", "Kingston Fury Beast", "Kingston ValueRAM", "Lenovo", "Lexar", "Mancer", "Micron", "Netac",
            "Patriot", "PNY", "Rise Mode", "Samsung", "SK Hynix", "TeamGroup", "XPG"],
    "ssd": ["ADATA", "Asgard", "Corsair", "Crucial", "Crucial BX500", "Crucial P3", "Hikvision", "Husky", "Intel",
            "Kingston", "Kingston A400", "Kingston NV2", "Kingston NV3", "Kioxia", "Lexar", "Mancer", "Micron", "Netac",
            "Patriot", "PNY", "Rise Mode", "Samsung", "Samsung 870 EVO", "Samsung 980", "SanDisk", "Seagate",
            "SK Hynix", "Solidigm", "TeamGroup", "Toshiba", "WD (Western Digital)", "WD Blue", "WD Green", "XPG"],
    "gpu": ["AMD Radeon RX 550", "AMD Radeon RX 6400", "AMD Radeon RX 6500 XT", "AMD Radeon RX 6600",
            "AMD Radeon RX 7600", "AMD Radeon Pro W6400", "Intel Arc A380", "Intel Arc A750",
            "NVIDIA GeForce GT 730", "NVIDIA GeForce GT 1030", "NVIDIA GeForce GTX 1650", "NVIDIA GeForce RTX 3050",
            "NVIDIA GeForce RTX 3060", "NVIDIA GeForce RTX 4060", "NVIDIA GeForce RTX 4060 Ti", "NVIDIA RTX A2000",
            "NVIDIA RTX A4000", "NVIDIA T400", "NVIDIA T600", "NVIDIA T1000",
            "Afox", "ASRock", "ASUS", "Colorful", "EVGA", "Gainward", "Galax", "Gigabyte", "Inno3D", "MSI", "Palit",
            "PCYes", "PNY", "PowerColor", "Sapphire", "XFX", "Zotac"],
}
# Mesmo padrão dos modelos cadastrados na tela (ver padronizar_modelo): MARCA em maiúsculas.
MARCAS_PERIFERICO = {
    "Monitor": ["ACER", "AOC", "ASUS", "BENQ", "DELL", "HP", "LENOVO", "LG", "PHILIPS", "POSITIVO", "SAMSUNG", "VIEWSONIC"],
    "Mouse": ["C3TECH", "DELL", "HP", "LENOVO", "LOGITECH", "LOGITECH M190", "MICROSOFT", "MULTILASER", "REDRAGON",
              "RAZER", "VINIK"],
    "Teclado": ["C3TECH", "DELL", "HP", "LENOVO", "LOGITECH", "MICROSOFT", "MULTILASER", "REDRAGON", "RAZER", "VINIK"],
    "Kit Mouse e Teclado": ["DELL PRO KM5221W", "DELL KM3322W", "LOGITECH MK235"],
    "Headset": ["EDIFIER", "FORTREK", "HYPERX", "JABRA", "JBL", "LOGITECH", "LOGITECH H390", "MULTILASER",
                "PLANTRONICS (Poly)", "REDRAGON", "SONY"],
}
GRUPOS_UPGRADE = [
    ("empresa", "Decisão da empresa"),
    ("ciclo", "Desempenho e ciclo de vida"),
]
MOTIVOS_UPGRADE = {
    "funcao": {"grupo": "empresa", "rotulo": "Necessidade da função",
               "ajuda": "A função passou a exigir mais desempenho (sistemas, planilhas pesadas, várias telas…)."},
    "padronizacao": {"grupo": "empresa", "rotulo": "Padronização ou renovação do parque",
                     "ajuda": "Melhoria planejada em vários equipamentos."},
    "mudanca_funcao": {"grupo": "empresa", "rotulo": "Mudança de função, setor ou modalidade",
                       "ajuda": "Ex.: passou para home office e recebeu monitor ou headset."},
    "ergonomia": {"grupo": "empresa", "rotulo": "Ergonomia ou recomendação médica",
                  "ajuda": "Monitor maior, teclado/mouse ergonômico, headset…"},
    "lentidao": {"grupo": "ciclo", "rotulo": "Lentidão ou desempenho insuficiente",
                 "ajuda": "O equipamento ficou lento para as tarefas do dia a dia."},
    "capacidade": {"grupo": "ciclo", "rotulo": "Memória ou armazenamento no limite",
                   "ajuda": "Disco cheio, memória sempre esgotada."},
    "defasado": {"grupo": "ciclo", "rotulo": "Componente defasado ou sem suporte",
                 "ajuda": "Ex.: troca de HD por SSD, memória antiga, periférico gasto."},
}

# Termos assinados fora do sistema (papel, outro sistema): o arquivo fica em saida/inventario/anexos/.
TIPOS_TERMO = {"entrega": "Entrega", "devolucao": "Devolução"}
FORMATOS_ANEXO = [(b"%PDF-", ".pdf", "application/pdf"), (b"\xff\xd8\xff", ".jpg", "image/jpeg"),
                  (b"\x89PNG\r\n\x1a\n", ".png", "image/png")]
MAX_BYTES_ANEXO = 15 * 1024 * 1024

# Troca de pilhas (mouse, teclado, headset sem fio...): só registro de consumo, não afeta a nota de cuidado.
TIPOS_PILHA = {"AA": "Pilha AA (normal)", "AAA": "Pilha AAA (palito)"}
MAX_PILHAS = 48
# Equipamentos que costumam usar pilha: aparecem primeiro na escolha do equipamento.
USAM_PILHA = ("Mouse", "Teclado", "Kit Mouse e Teclado", "Headset")

TIPOS = gerador.TIPOS_ATIVO + gerador.ACESSORIOS

_trava = threading.Lock()


class ErroInventario(ValueError):
    pass


# ---------------------------------------------------------------- leitura e gravação
def _vazio():
    return {"versao": 1, "colaboradores": {}}


def ler():
    if not os.path.exists(ARQUIVO):
        return _vazio()
    with open(ARQUIVO, encoding="utf-8") as f:
        dados = json.load(f)
    dados.setdefault("colaboradores", {})
    return dados


def _gravar(dados):
    os.makedirs(PASTA, exist_ok=True)
    if os.path.exists(ARQUIVO):  # cópia do dia antes da primeira alteração (desfaz uma migração errada)
        pasta_bkp = os.path.join(PASTA, "backups")
        os.makedirs(pasta_bkp, exist_ok=True)
        bkp = os.path.join(pasta_bkp, f"inventario_{gerador.hoje():%Y%m%d}.json")
        if not os.path.exists(bkp):
            shutil.copy2(ARQUIVO, bkp)
    tmp = ARQUIVO + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=1)
    os.replace(tmp, ARQUIVO)


def _agora():
    return datetime.now(gerador.FUSO).isoformat(timespec="seconds")


def _novo_id():
    return secrets.token_hex(6)


def _registro(dados, id_, nome="", email=""):
    """Registro do colaborador (criado na primeira alteração). Nome e e-mail sempre atualizados."""
    c = dados["colaboradores"].setdefault(id_, {"id": id_, "situacao": "normal", "itens": [], "baixados": [],
                                                 "trocas": [], "eventos": []})
    if nome:
        c["nome"] = nome
    if email:
        c["email"] = email
    return c


def _evento(c, por, acao, texto):
    c["eventos"].append({"em": _agora(), "por": por, "acao": acao, "texto": texto})


# ---------------------------------------------------------------- validação de itens
def _sem_acento(s):
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower().strip()


def categoria(tipo):
    return "ativo" if tipo in gerador.TIPOS_ATIVO else "acessorio"


def nome_item(i):
    return gerador.nome_acessorio(i) if i.get("tipo") == "Outro" else i.get("tipo", "")


def descrever(i):
    """'Notebook DELL G15 5530 (patr. 123)' para eventos e histórico."""
    partes = [nome_item(i), i.get("marca_modelo", "")]
    texto = " ".join(p for p in partes if p)
    if i.get("patrimonio"):
        texto += f" (patr. {i['patrimonio']})"
    if int(i.get("quantidade") or 1) > 1:
        texto += f" × {i['quantidade']}"
    return texto


def _txt(d, chave, limite=120):
    v = d.get(chave)
    if v is None:
        return ""
    if not isinstance(v, (str, int)) or isinstance(v, bool):
        raise ErroInventario("Dados inválidos.")
    return str(v).strip()[:limite]


def _data(valor, rotulo, obrigatoria=False):
    if not valor:
        if obrigatoria:
            raise ErroInventario(f"Informe {rotulo}.")
        return ""
    try:
        d = date.fromisoformat(valor)
    except ValueError:
        raise ErroInventario(f"{rotulo[0].upper() + rotulo[1:]} inválida.") from None
    if d > gerador.hoje():
        raise ErroInventario(f"{rotulo[0].upper() + rotulo[1:]} não pode ser no futuro.")
    if d.year < 2000:
        raise ErroInventario(f"{rotulo[0].upper() + rotulo[1:]} inválida.")
    return d.isoformat()


def validar_item(d):
    """Campos do item -> item limpo. O patrimônio é opcional, como no termo."""
    if not isinstance(d, dict):
        raise ErroInventario("Dados inválidos.")
    item = {k: _txt(d, k) for k in ("tipo", "descricao", "marca_modelo", "patrimonio", "estado")}
    item["obs"] = _txt(d, "obs", 200)
    if item["tipo"] not in TIPOS:
        raise ErroInventario("Escolha o tipo do item.")
    if item["tipo"] == "Outro" and not item["descricao"]:
        raise ErroInventario("Descreva qual é o acessório.")
    if item["tipo"] != "Outro":
        item["descricao"] = ""
    if item["estado"] not in gerador.ESTADOS:
        raise ErroInventario("Escolha o estado de conservação.")
    if categoria(item["tipo"]) == "ativo" and not item["marca_modelo"]:
        raise ErroInventario("Informe a marca/modelo do ativo.")
    q = d.get("quantidade", 1)
    if isinstance(q, str) and q.strip().isdigit():
        q = int(q)
    if not isinstance(q, int) or isinstance(q, bool) or not 1 <= q <= 99:
        raise ErroInventario("Quantidade deve ser de 1 a 99.")
    item["quantidade"] = 1 if categoria(item["tipo"]) == "ativo" else q
    item["categoria"] = categoria(item["tipo"])
    item["desde"] = _data(_txt(d, "desde", 10), "a data de entrega")
    return item


def _chave_patrimonio(p):
    return re.sub(r"[\s.\-/]", "", (p or "").upper())


def _conferir_patrimonio(dados, item, ignorar_id=None):
    """O mesmo patrimônio não pode estar em posse de duas pessoas (erro comum ao migrar planilhas).
    ignorar_id: id (ou lista de ids) dos itens que estão saindo da posse na mesma operação."""
    chave = _chave_patrimonio(item.get("patrimonio"))
    if not chave:
        return
    ignorar = {ignorar_id} if isinstance(ignorar_id, str) else set(ignorar_id or ())
    for c in dados["colaboradores"].values():
        for i in c["itens"]:
            if i["id"] not in ignorar and _chave_patrimonio(i.get("patrimonio")) == chave:
                dono = c.get("nome") or c.get("email") or "outro colaborador"
                raise ErroInventario(f"O patrimônio/série {item['patrimonio']} já está em posse de {dono} "
                                     f"({descrever(i)}). Dê baixa lá antes de incluir aqui.")


def _achar_item(c, item_id):
    if not RE_ID_ITEM.match(item_id or ""):
        raise ErroInventario("Item não encontrado.")
    for i in c["itens"]:
        if i["id"] == item_id:
            return i
    raise ErroInventario("Item não encontrado (talvez já tenha recebido baixa). Recarregue a página.")


# ---------------------------------------------------------------- operações
def incluir(id_, nome, email, campos, por):
    item = validar_item(campos)
    with _trava:
        dados = ler()
        _conferir_patrimonio(dados, item)
        c = _registro(dados, id_, nome, email)
        item.update(id=_novo_id(), registrado_em=_agora(), registrado_por=por)
        c["itens"].append(item)
        if c.get("situacao") in SEM_ATIVOS:
            c["situacao"] = "normal"
        _evento(c, por, "inclusao", f"Incluído: {descrever(item)}")
        _gravar(dados)
    return item


def _item_do_termo(t, desde):
    """Item do termo (ativo ou acessório) no formato da posse."""
    tipo = t.get("tipo", "")
    return {"tipo": tipo, "descricao": (t.get("descricao") or "") if tipo == "Outro" else "",
            "marca_modelo": t.get("marca_modelo", "") or "", "patrimonio": t.get("patrimonio", "") or "",
            "estado": t.get("estado", "") or "", "obs": t.get("obs", "") or "",
            "quantidade": 1 if categoria(tipo) == "ativo" else int(t.get("quantidade") or 1),
            "categoria": categoria(tipo), "desde": desde}


def _mesmo_item(a, b):
    """Mesmo patrimônio; sem patrimônio em algum dos dois, mesmo tipo/nome e mesmo modelo."""
    pa, pb = _chave_patrimonio(a.get("patrimonio")), _chave_patrimonio(b.get("patrimonio"))
    if pa and pb:
        return pa == pb
    return (a.get("tipo") == b.get("tipo") and _sem_acento(nome_item(a)) == _sem_acento(nome_item(b))
            and _sem_acento(a.get("marca_modelo")) == _sem_acento(b.get("marca_modelo")))


def registrar_termo(id_, nome, email, tipo_termo, itens_termo, data_termo, base, por):
    """Termo gerado -> posse no Controle de ativos.
    Entrega: inclui o que ainda não está em posse. Devolução: dá baixa (devolvido) no que está em posse.
    Devolve {"incluidos": [...], "baixados": [...], "ignorados": [...]} (textos)."""
    desde = data_termo.isoformat() if hasattr(data_termo, "isoformat") else str(data_termo or "")[:10]
    data_br = date.fromisoformat(desde).strftime("%d/%m/%Y") if desde else ""
    rotulo = f"termo de {'devolução' if tipo_termo == 'devolucao' else 'entrega'} de {data_br}".strip()
    res = {"incluidos": [], "baixados": [], "ignorados": []}
    with _trava:
        dados = ler()
        c = _registro(dados, id_, nome, email)
        for t in itens_termo:
            if t.get("tipo") not in TIPOS:
                continue
            novo = _item_do_termo(t, desde)
            em_posse = [i for i in c["itens"] if _mesmo_item(i, novo)]
            if tipo_termo == "devolucao":
                if not em_posse:
                    res["ignorados"].append(f"{descrever(novo)}: não estava em posse")
                    continue
                item, qtd = em_posse[0], novo["quantidade"]
                if item["categoria"] == "acessorio" and int(item.get("quantidade") or 1) > qtd:
                    item["quantidade"] = int(item.get("quantidade") or 1) - qtd
                    texto = f"Devolvido pelo {rotulo}: {descrever(novo)} (restam {item['quantidade']})"
                else:
                    c["itens"].remove(item)
                    item["baixa"] = {"motivo": "devolvido", "obs": f"Devolvido pelo {rotulo}.", "em": _agora(),
                                     "por": por, "termo": base}
                    c["baixados"].append(item)
                    texto = f"Baixa de {descrever(item)}: devolvido pelo {rotulo}"
                _evento(c, por, "baixa", texto)
                res["baixados"].append(descrever(novo))
                continue
            # entrega
            if em_posse:
                res["ignorados"].append(f"{descrever(novo)}: já estava em posse")
                continue
            try:
                _conferir_patrimonio(dados, novo)
            except ErroInventario as e:
                _evento(c, por, "aviso", f"Não incluído pelo {rotulo}: {e}")
                res["ignorados"].append(str(e))
                continue
            novo.update(id=_novo_id(), registrado_em=_agora(), registrado_por=por, termo=base)
            c["itens"].append(novo)
            _evento(c, por, "inclusao", f"Incluído pelo {rotulo}: {descrever(novo)}")
            res["incluidos"].append(descrever(novo))
        if res["incluidos"] and c.get("situacao") in SEM_ATIVOS:
            c["situacao"] = "normal"
        if res["incluidos"] or res["baixados"] or res["ignorados"]:
            _gravar(dados)
    return res


def estornar_termo(base, por):
    """Termo excluído: tira da posse o que ele incluiu e devolve à posse o que ele baixou."""
    desfeitos = []
    with _trava:
        dados = ler()
        for c in dados["colaboradores"].values():
            for i in [i for i in c["itens"] if i.get("termo") == base]:
                c["itens"].remove(i)
                i["baixa"] = {"motivo": "engano", "obs": "Termo excluído.", "em": _agora(), "por": por}
                c["baixados"].append(i)
                _evento(c, por, "baixa", f"Retirado da posse (termo excluído): {descrever(i)}")
                desfeitos.append(descrever(i))
            for i in [i for i in c["baixados"] if (i.get("baixa") or {}).get("termo") == base]:
                c["baixados"].remove(i)
                i.pop("baixa", None)
                c["itens"].append(i)
                _evento(c, por, "inclusao", f"Voltou à posse (termo de devolução excluído): {descrever(i)}")
                desfeitos.append(descrever(i))
        if desfeitos:
            _gravar(dados)
    return desfeitos


def editar(id_, item_id, campos, por):
    novo = validar_item(campos)
    with _trava:
        dados = ler()
        c = dados["colaboradores"].get(id_)
        if not c:
            raise ErroInventario("Colaborador sem itens cadastrados.")
        item = _achar_item(c, item_id)
        _conferir_patrimonio(dados, novo, ignorar_id=item_id)
        mudou = [f"{k}: “{item.get(k, '')}” → “{novo[k]}”" for k in
                 ("tipo", "descricao", "marca_modelo", "patrimonio", "estado", "quantidade", "desde", "obs")
                 if str(item.get(k, "")) != str(novo[k])]
        if not mudou:
            return item
        item.update(novo)
        _evento(c, por, "edicao", f"Corrigido {descrever(item)} — " + "; ".join(mudou))
        _gravar(dados)
    return item


def baixar(id_, item_id, motivo, obs, por, conservado=False):
    """conservado=True (só na devolução): o TI conferiu que voltou em bom estado -> ponto positivo na nota."""
    if motivo not in BAIXAS:
        raise ErroInventario("Escolha o motivo da baixa.")
    obs = (obs or "").strip()[:300]
    if not obs:
        raise ErroInventario("Descreva a baixa (ex.: devolvido no desligamento, conferido pelo TI).")
    with _trava:
        dados = ler()
        c = dados["colaboradores"].get(id_)
        if not c:
            raise ErroInventario("Colaborador sem itens cadastrados.")
        item = _achar_item(c, item_id)
        c["itens"].remove(item)
        item["baixa"] = {"motivo": motivo, "obs": obs, "em": _agora(), "por": por}
        c["baixados"].append(item)
        _evento(c, por, "baixa", f"Baixa de {descrever(item)}: {BAIXAS[motivo]}. {obs}")
        if conservado is True and motivo == "devolvido":
            _novo_bonus(c, "devolucao_conservada", gerador.hoje().isoformat(), f"{descrever(item)} devolvido em bom estado. {obs}", por)
        _gravar(dados)


def trocar(id_, item_id, motivo, descricao, data_troca, campos_novo, por):
    if motivo not in MOTIVOS:
        raise ErroInventario("Escolha o motivo da troca.")
    descricao = (descricao or "").strip()[:500]
    if not descricao:
        raise ErroInventario("Descreva o que aconteceu (o que foi constatado no equipamento).")
    quando = _data(data_troca, "a data da troca", obrigatoria=True)
    novo = validar_item(campos_novo)
    with _trava:
        dados = ler()
        c = dados["colaboradores"].get(id_)
        if not c:
            raise ErroInventario("Colaborador sem itens cadastrados.")
        antigo = _achar_item(c, item_id)
        if categoria(novo["tipo"]) != antigo["categoria"]:
            raise ErroInventario("Na troca, ativo é trocado por ativo e acessório por acessório.")
        _conferir_patrimonio(dados, novo, ignorar_id=item_id)
        troca_id = _novo_id()
        novo.update(id=_novo_id(), registrado_em=_agora(), registrado_por=por, desde=novo["desde"] or quando,
                    troca_de=antigo["id"])
        c["itens"][c["itens"].index(antigo)] = novo
        antigo["baixa"] = {"motivo": "troca", "obs": descricao, "em": _agora(), "por": por, "troca": troca_id}
        c["baixados"].append(antigo)
        c["trocas"].append({"id": troca_id, "data": quando, "registrado_em": _agora(), "por": por,
                            "tipo": antigo["tipo"], "motivo": motivo, "descricao": descricao,
                            "antigo": {k: antigo.get(k, "") for k in ("tipo", "descricao", "marca_modelo", "patrimonio", "estado")},
                            "novo": {k: novo.get(k, "") for k in ("tipo", "descricao", "marca_modelo", "patrimonio", "estado")}})
        _evento(c, por, "troca", f"Troca ({MOTIVOS[motivo]['rotulo']}): {descrever(antigo)} → {descrever(novo)}. {descricao}")
        _gravar(dados)
    return novo


def _opcao(d, chave, opcoes, erro, obrigatoria=True):
    v = _txt(d, chave, 30)
    if (v or obrigatoria) and v not in opcoes:
        raise ErroInventario(erro)
    return v


def _componente(tipo, d):
    """Dados do componente novo (RAM, SSD ou placa de vídeo) -> dict com os campos e o "texto" da configuração."""
    d = d if isinstance(d, dict) else {}
    marca, serie = _txt(d, "marca_modelo"), _txt(d, "serie", 60)
    if tipo == "ram":
        cap = _opcao(d, "capacidade", RAM_CAPACIDADES, "Informe a nova capacidade total de memória RAM.")
        ddr = _opcao(d, "tipo_memoria", RAM_TIPOS, "Informe o tipo da memória (DDR3, DDR4 ou DDR5).")
        info, texto = {"capacidade": cap, "tipo_memoria": ddr}, f"{cap} {ddr}"
    elif tipo == "ssd":
        cap = _opcao(d, "capacidade", SSD_CAPACIDADES, "Informe a capacidade de armazenamento do novo SSD.")
        interface = _opcao(d, "interface", SSD_INTERFACES, "Interface do SSD inválida.", obrigatoria=False)
        info, texto = {"capacidade": cap, "interface": interface}, " ".join(p for p in (f"SSD {cap}", interface) if p)
    else:
        if not marca:
            raise ErroInventario("Informe a marca/modelo da placa de vídeo.")
        mem = _opcao(d, "memoria", GPU_MEMORIAS, "Memória da placa de vídeo inválida.", obrigatoria=False)
        info, texto = {"memoria": mem}, " ".join(p for p in (marca, mem) if p)
    if marca and tipo != "gpu":
        texto += f" ({marca})"
    if serie:
        texto += f" · série {serie}"
    return {**info, "marca_modelo": marca, "serie": serie, "texto": texto}


def upgrade(id_, item_id, d, por):
    """Registra um upgrade a partir de um item em posse.

    Componente (RAM, SSD, placa de vídeo): só em notebook/desktop; atualiza item["config"].
    Periférico: inclui o item novo; os itens marcados em "substitui" saem da posse (baixa "upgrade").
    """
    if not isinstance(d, dict):
        raise ErroInventario("Dados inválidos.")
    chave = d.get("upgrade")
    if chave not in UPGRADES:
        raise ErroInventario("Escolha o que está recebendo upgrade.")
    if d.get("motivo") not in MOTIVOS_UPGRADE:
        raise ErroInventario("Escolha o motivo do upgrade.")
    motivo, up = d["motivo"], UPGRADES[chave]
    descricao = _txt(d, "descricao", 500)
    quando = _data(_txt(d, "data", 10), "a data do upgrade", obrigatoria=True)
    if "tipo" in up:
        novo = validar_item(d.get("novo"))
        if novo["tipo"] != up["tipo"]:
            raise ErroInventario(f"O item entregue precisa ser do tipo {up['tipo']}.")
        substitui = d.get("substitui") or []
        if not isinstance(substitui, list) or not all(isinstance(s, str) for s in substitui):
            raise ErroInventario("Dados inválidos.")
    else:
        comp = _componente(chave, d.get("componente"))
        anterior = _txt(d.get("componente") if isinstance(d.get("componente"), dict) else {}, "anterior", 80)
    with _trava:
        dados = ler()
        c = dados["colaboradores"].get(id_)
        if not c:
            raise ErroInventario("Colaborador sem itens cadastrados.")
        item = _achar_item(c, item_id)
        reg = {"id": _novo_id(), "data": quando, "registrado_em": _agora(), "por": por, "upgrade": chave,
               "motivo": motivo, "descricao": descricao,
               "origem": {k: item.get(k, "") for k in ("tipo", "descricao", "marca_modelo", "patrimonio")}}
        if "tipo" not in up:
            if item["tipo"] not in COMPUTADORES:
                raise ErroInventario(f"{up['rotulo']} é registrado no notebook ou desktop do colaborador.")
            config = item.setdefault("config", {})
            reg.update(componente=comp, antes=config.get(chave) or anterior, depois=comp["texto"])
            config[chave] = comp["texto"]
            texto = f"Upgrade de {up['rotulo']} em {descrever(item)}: {reg['antes'] or 'anterior não informado'} → {comp['texto']}"
        else:
            antigos = [_achar_item(c, s) for s in dict.fromkeys(substitui)]
            errados = [a for a in antigos if a["tipo"] not in up["substitui"]]
            if errados:
                raise ErroInventario(f"{nome_item(errados[0])} não pode ser substituído por {up['rotulo'].lower()}.")
            _conferir_patrimonio(dados, novo, ignorar_id=[a["id"] for a in antigos])
            novo.update(id=_novo_id(), registrado_em=_agora(), registrado_por=por, desde=novo["desde"] or quando,
                        upgrade=reg["id"])
            for a in antigos:
                c["itens"].remove(a)
                a["baixa"] = {"motivo": "upgrade", "obs": descricao or MOTIVOS_UPGRADE[motivo]["rotulo"], "em": _agora(),
                              "por": por, "upgrade": reg["id"]}
                c["baixados"].append(a)
            c["itens"].append(novo)
            reg.update(novo={k: novo.get(k, "") for k in ("tipo", "descricao", "marca_modelo", "patrimonio", "estado")},
                       novo_id=novo["id"], substituidos=[descrever(a) for a in antigos])
            texto = f"Upgrade ({up['rotulo']}): entregue {descrever(novo)}" + \
                    (f" no lugar de {', '.join(reg['substituidos'])}" if antigos else " (item adicional)")
        c.setdefault("upgrades", []).append(reg)
        _evento(c, por, "upgrade", f"{texto}. Motivo: {MOTIVOS_UPGRADE[motivo]['rotulo']}." + (f" {descricao}" if descricao else ""))
        _gravar(dados)
    return reg


def texto_upgrade(u):
    """'16 GB DDR4 (antes: 8 GB DDR4)' ou 'Monitor LG 27" (patr. 9) no lugar de Monitor AOC' para histórico e CSV."""
    if u.get("novo"):
        return descrever(u["novo"]) + (f" no lugar de {', '.join(u['substituidos'])}" if u.get("substituidos") else " (adicional)")
    return u.get("depois", "") + (f" (antes: {u['antes']})" if u.get("antes") else "")


# ---------------------------------------------------------------- termos assinados fora do sistema
def _pasta_anexos():
    return os.path.join(PASTA, "anexos")


def assinatura_vinculada(c, base):
    """Assinatura (anexo válido) já vinculada ao termo gerado `base`, ou None."""
    return next((t for t in (c or {}).get("termos_externos", [])
                 if t.get("termo") == base and not t.get("desconsiderado")), None)


def anexar_termo(id_, nome, email, tipo, data_assinatura, obs, nome_arquivo, conteudo, por, termo=None):
    """Guarda o termo já assinado (PDF ou foto) e o registra como assinado, cobrindo os itens em posse agora.
    Com `termo` ({"base", "gerado_em" (AAAA-MM-DD), "itens"}), o arquivo é a assinatura daquele termo gerado aqui
    (assinado fora da D4Sign): cobre os itens do termo e fica ligado a ele (Termo 1 -> Assinatura 1)."""
    if tipo not in TIPOS_TERMO:
        raise ErroInventario("Escolha se é termo de entrega ou de devolução.")
    quando = _data(data_assinatura, "a data da assinatura", obrigatoria=True)
    if termo and quando < termo["gerado_em"]:
        raise ErroInventario(f"A assinatura não pode ser anterior à geração do termo "
                             f"({date.fromisoformat(termo['gerado_em']):%d/%m/%Y}).")
    obs = (obs or "").strip()[:300]
    if not conteudo:
        raise ErroInventario("Escolha o arquivo do termo assinado.")
    if len(conteudo) > MAX_BYTES_ANEXO:
        raise ErroInventario(f"Arquivo grande demais: envie até {MAX_BYTES_ANEXO // (1024 * 1024)} MB.")
    formato = next((f for f in FORMATOS_ANEXO if conteudo.startswith(f[0])), None)
    if not formato:
        raise ErroInventario("Envie o termo em PDF, JPG ou PNG.")
    nome_original = os.path.basename((nome_arquivo or "").replace("\\", "/")).lstrip(". ").strip()[:120] or f"termo{formato[1]}"
    with _trava:
        dados = ler()
        c = _registro(dados, id_, nome, email)
        if termo and assinatura_vinculada(c, termo["base"]):
            raise ErroInventario("Este termo já tem uma assinatura anexada. Desconsidere a atual para anexar outra.")
        if not termo and tipo == "entrega" and not c["itens"]:
            raise ErroInventario("Inclua primeiro os itens em posse (ou importe a planilha): o termo de entrega "
                                 "anexado é conferido com eles.")
        itens = termo["itens"] if termo else c["itens"]
        anexo_id = _novo_id()
        os.makedirs(_pasta_anexos(), exist_ok=True)
        arquivo = anexo_id + formato[1]
        with open(os.path.join(_pasta_anexos(), arquivo), "wb") as f:
            f.write(conteudo)
        registro = {"id": anexo_id, "tipo": tipo, "data": quando, "obs": obs, "arquivo": arquivo,
                    "mimetype": formato[2], "nome_original": nome_original, "anexado_em": _agora(), "por": por,
                    "itens": [{k: i.get(k, "") for k in ("tipo", "descricao", "marca_modelo", "patrimonio",
                                                          "quantidade", "categoria")} for i in itens]}
        if termo:
            registro["termo"] = termo["base"]
        c.setdefault("termos_externos", []).append(registro)
        if termo:
            texto = (f"Assinatura do termo de {TIPOS_TERMO[tipo].lower()} gerado em "
                     f"{date.fromisoformat(termo['gerado_em']):%d/%m/%Y} anexada (assinado fora do sistema em "
                     f"{date.fromisoformat(quando):%d/%m/%Y}, arquivo {nome_original})")
        else:
            texto = (f"Termo de {TIPOS_TERMO[tipo].lower()} assinado fora do sistema anexado "
                     f"(assinado em {date.fromisoformat(quando):%d/%m/%Y}, arquivo {nome_original})")
        _evento(c, por, "termo_anexado", texto + (f". {obs}" if obs else ""))
        _gravar(dados)
    return registro


def _achar_anexo(c, anexo_id):
    if not RE_ID_ITEM.match(anexo_id or "") or not c:
        raise ErroInventario("Termo anexado não encontrado.")
    for t in c.get("termos_externos", []):
        if t["id"] == anexo_id:
            return t
    raise ErroInventario("Termo anexado não encontrado.")


def arquivo_anexo(id_, anexo_id):
    """(pasta, arquivo, mimetype, nome original) do termo anexado."""
    t = _achar_anexo(ler()["colaboradores"].get(id_), anexo_id)
    return _pasta_anexos(), t["arquivo"], t["mimetype"], t["nome_original"]


def desconsiderar_termo(id_, anexo_id, motivo, por):
    """Anexo errado: deixa de valer, mas o arquivo e o registro continuam guardados (auditoria)."""
    motivo = (motivo or "").strip()[:300]
    if not motivo:
        raise ErroInventario("Descreva por que o termo anexado deve ser desconsiderado.")
    with _trava:
        dados = ler()
        c = dados["colaboradores"].get(id_)
        t = _achar_anexo(c, anexo_id)
        if t.get("desconsiderado"):
            raise ErroInventario("Este termo já foi desconsiderado.")
        t["desconsiderado"] = {"em": _agora(), "por": por, "motivo": motivo}
        _evento(c, por, "termo_desconsiderado", f"Termo anexado {t['nome_original']} desconsiderado: {motivo}")
        _gravar(dados)


def definir_situacao(id_, nome, email, situacao, obs, por):
    if situacao not in SITUACOES:
        raise ErroInventario("Situação inválida.")
    obs = (obs or "").strip()[:300]
    with _trava:
        dados = ler()
        c = _registro(dados, id_, nome, email)
        if situacao in SEM_ATIVOS and c["itens"]:
            raise ErroInventario("Este colaborador tem itens em posse. Dê baixa neles antes.")
        if c.get("situacao") == situacao:
            return
        c["situacao"], c["situacao_obs"] = situacao, obs
        _evento(c, por, "situacao", f"Situação: {SITUACOES[situacao]}" + (f". {obs}" if obs else ""))
        _gravar(dados)


# ---------------------------------------------------------------- nota de cuidado
def _data_troca(t):
    try:
        return date.fromisoformat(t.get("data", ""))
    except ValueError:
        return gerador.hoje()


def _fator_tempo(quando, hoje):
    """Peso da troca pelo tempo: inteiro nos primeiros 12 meses, depois cai em linha reta até zerar aos 24."""
    dias = (hoje - quando).days
    if dias >= PRAZO_PENALIDADE_DIAS:
        return 0.0
    if dias <= PESO_INTEGRAL_DIAS:
        return 1.0
    return (PRAZO_PENALIDADE_DIAS - dias) / (PRAZO_PENALIDADE_DIAS - PESO_INTEGRAL_DIAS)


def nota(trocas, hoje=None, bonus=()):
    """{"nota", "faixa", "classe", "detalhes", "perdidos", "ganhos"}.

    A nota sobe de três jeitos: a perda de cada troca diminui com o tempo (_fator_tempo), pontos positivos
    dos últimos 12 meses devolvem pontos (BONUS, com limite por tipo) e a reincidência só conta em 12 meses.
    Pontos positivos recuperam o que foi perdido, mas a nota nunca passa de 10.
    """
    hoje = hoje or gerador.hoje()
    perdidos, ganhos, detalhes, culpa_12m = 0.0, 0.0, [], {}
    for t in trocas:
        m = MOTIVOS.get(t.get("motivo"), {})
        quando = _data_troca(t)
        fator = _fator_tempo(quando, hoje)
        if not m.get("peso") or not fator:
            continue
        peso = round(m["peso"] * fator, 1)
        perdidos += peso
        detalhes.append(f"−{peso:g} · {m['rotulo']} ({t.get('tipo')}, {quando:%d/%m/%Y})"
                        + (f" — era −{m['peso']:g}, diminui com o tempo" if fator < 1 else ""))
        if quando >= hoje - timedelta(days=365):
            culpa_12m[t.get("tipo")] = culpa_12m.get(t.get("tipo"), 0) + 1
    for tipo, n in culpa_12m.items():
        if n >= 2:
            extra = PESO_REINCIDENCIA * (n - 1)
            perdidos += extra
            detalhes.append(f"−{extra:g} · Reincidência: {n} trocas com responsabilidade em {tipo} em 12 meses")
    contados = {}
    for b in sorted(bonus, key=lambda b: b.get("data", ""), reverse=True):
        info, quando = BONUS.get(b.get("motivo")), _data_troca(b)
        if not info or b.get("cancelado") or quando < hoje - timedelta(days=BONUS_VALIDADE_DIAS):
            continue
        contados[b["motivo"]] = contados.get(b["motivo"], 0) + 1
        if contados[b["motivo"]] > info["limite_ano"]:
            detalhes.append(f"+0 · {info['rotulo']} ({quando:%d/%m/%Y}) — passou do limite de {info['limite_ano']} por ano")
            continue
        ganhos += info["pontos"]
        detalhes.append(f"+{info['pontos']:g} · {info['rotulo']} ({quando:%d/%m/%Y})")
    valor = round(min(10.0, max(0.0, 10.0 - perdidos) + ganhos), 1)
    _, faixa, classe = next(f for f in FAIXAS if valor >= f[0])
    return {"nota": valor, "faixa": faixa, "classe": classe, "detalhes": detalhes,
            "perdidos": round(perdidos, 1), "ganhos": round(ganhos, 1)}


def nota_colaborador(c):
    return nota(c.get("trocas", []), bonus=c.get("bonus", []))


def registrar_bonus(id_, nome, email, motivo, data_bonus, descricao, por):
    """Ponto positivo lançado pelo TI/gestor: devolve pontos da nota de cuidado (até o máximo de 10)."""
    if motivo not in BONUS:
        raise ErroInventario("Escolha o tipo de ponto positivo.")
    descricao = (descricao or "").strip()[:300]
    if not descricao:
        raise ErroInventario("Descreva o que foi constatado (ex.: vistoria de 10/2026, notebook limpo e sem avarias).")
    quando = _data(data_bonus, "a data", obrigatoria=True)
    with _trava:
        dados = ler()
        c = _registro(dados, id_, nome, email)
        b = _novo_bonus(c, motivo, quando, descricao, por)
        _gravar(dados)
    return b


def _novo_bonus(c, motivo, quando, descricao, por):
    b = {"id": _novo_id(), "motivo": motivo, "data": quando, "descricao": descricao, "registrado_em": _agora(), "por": por}
    c.setdefault("bonus", []).append(b)
    _evento(c, por, "bonus", f"Ponto positivo (+{BONUS[motivo]['pontos']:g}): {BONUS[motivo]['rotulo']}. {descricao}")
    return b


def cancelar_bonus(id_, bonus_id, motivo, por):
    """Ponto positivo lançado por engano: deixa de contar, mas continua no histórico."""
    motivo = (motivo or "").strip()[:300]
    if not motivo:
        raise ErroInventario("Descreva por que o ponto positivo deve ser cancelado.")
    with _trava:
        dados = ler()
        c = dados["colaboradores"].get(id_)
        b = next((b for b in (c or {}).get("bonus", []) if b["id"] == bonus_id), None)
        if not b:
            raise ErroInventario("Ponto positivo não encontrado.")
        if b.get("cancelado"):
            raise ErroInventario("Este ponto positivo já foi cancelado.")
        b["cancelado"] = {"em": _agora(), "por": por, "motivo": motivo}
        _evento(c, por, "bonus_cancelado", f"Ponto positivo cancelado ({BONUS.get(b['motivo'], {}).get('rotulo', b['motivo'])}): {motivo}")
        _gravar(dados)


# ---------------------------------------------------------------- troca de pilhas
def registrar_pilhas(id_, nome, email, d, por):
    """Substituição de pilhas entregue ao colaborador: tipo (AA/AAA), quantidade, equipamento e data."""
    if not isinstance(d, dict):
        raise ErroInventario("Dados inválidos.")
    tipo = d.get("tipo")
    if tipo not in TIPOS_PILHA:
        raise ErroInventario("Escolha o tipo de pilha (AA ou AAA).")
    q = d.get("quantidade", 0)
    if isinstance(q, str) and q.strip().isdigit():
        q = int(q)
    if not isinstance(q, int) or isinstance(q, bool) or not 1 <= q <= MAX_PILHAS:
        raise ErroInventario(f"Quantidade de pilhas deve ser de 1 a {MAX_PILHAS}.")
    quando = _data(_txt(d, "data", 10), "a data da troca", obrigatoria=True)
    equipamento = _txt(d, "equipamento", 160)
    obs = _txt(d, "obs", 300)
    with _trava:
        dados = ler()
        c = _registro(dados, id_, nome, email)
        reg = {"id": _novo_id(), "data": quando, "tipo": tipo, "quantidade": q, "equipamento": equipamento,
               "obs": obs, "registrado_em": _agora(), "por": por}
        c.setdefault("pilhas", []).append(reg)
        _evento(c, por, "pilhas", f"Troca de pilhas: {q} × {TIPOS_PILHA[tipo]}"
                                  + (f" em {equipamento}" if equipamento else "") + (f". {obs}" if obs else ""))
        _gravar(dados)
    return reg


def cancelar_pilhas(id_, pilha_id, motivo, por):
    """Troca de pilhas lançada por engano: deixa de contar, mas continua no histórico."""
    motivo = (motivo or "").strip()[:300]
    if not motivo:
        raise ErroInventario("Descreva por que o registro deve ser cancelado.")
    with _trava:
        dados = ler()
        c = dados["colaboradores"].get(id_)
        p = next((p for p in (c or {}).get("pilhas", []) if p["id"] == pilha_id), None)
        if not p:
            raise ErroInventario("Registro de troca de pilhas não encontrado.")
        if p.get("cancelado"):
            raise ErroInventario("Este registro já foi cancelado.")
        p["cancelado"] = {"em": _agora(), "por": por, "motivo": motivo}
        _evento(c, por, "pilhas_cancelado", f"Troca de pilhas cancelada ({p['quantidade']} × "
                                            f"{TIPOS_PILHA.get(p['tipo'], p['tipo'])}): {motivo}")
        _gravar(dados)


# ---------------------------------------------------------------- catálogo de modelos
def catalogo(extras=()):
    """Modelos sugeridos por tipo: lista do gerador + o que já foi usado em termos e no inventário."""
    modelos = {t: list(dict.fromkeys(gerador.MODELOS.get(t, []) + MARCAS_PERIFERICO.get(t, []))) for t in TIPOS}
    vistos = {t: {_sem_acento(m) for m in ms} for t, ms in modelos.items()}

    def add(tipo, modelo):
        modelo = (modelo or "").strip()
        if tipo in modelos and modelo and _sem_acento(modelo) not in vistos[tipo]:
            vistos[tipo].add(_sem_acento(modelo))
            modelos[tipo].append(modelo)

    dados = ler()
    for m in dados.get("modelos", []):
        if not m.get("removido"):
            add(m["tipo"], m["modelo"])
    for tipo, modelo in extras:
        add(tipo, modelo)
    for c in dados["colaboradores"].values():
        for i in c["itens"] + c["baixados"]:
            add(i.get("tipo"), i.get("marca_modelo"))
    return {t: sorted(ms, key=_sem_acento) for t, ms in modelos.items()}


TIPOS_CADASTRO = [t for t in TIPOS if t != "Outro"]  # "Outro" não tem lista: a descrição é livre


def modelos_cadastrados():
    """Modelos cadastrados na tela (ativos de uso na empresa), sem os removidos."""
    return [m for m in ler().get("modelos", []) if not m.get("removido")]


def modelos_por_tipo():
    """{tipo: [modelos]} = lista fixa + cadastrados (usado nas listas do formulário do termo).
    Ativos: só modelos (viram uma lista de escolha). Acessórios: também as marcas, como sugestão."""
    r = {t: list(ms) for t, ms in gerador.MODELOS.items()}
    for t, ms in MARCAS_PERIFERICO.items():
        if categoria(t) == "acessorio":
            r[t] = list(ms)
    for m in modelos_cadastrados():
        lista = r.setdefault(m["tipo"], [])
        if _sem_acento(m["modelo"]) not in {_sem_acento(x) for x in lista}:
            lista.append(m["modelo"])
    return {t: sorted(ms, key=_sem_acento) for t, ms in r.items()}


# Padrão de nome dos modelos: MARCA em maiúsculas + nome do modelo com inicial maiúscula + códigos em maiúsculas.
# Monitor: MARCA TAMANHO" MODELO (ex.: AOC 21,5" 22B35HM23/57).
_RE_TAMANHO = re.compile(r'(?<![\w/,.])(\d{2})(?:[.,](\d))?\s*(?:"|\'\'|”|″|pol(?:egadas?)?\.?)(?!\w)', re.I)
SIGLAS_MODELO = {"USB", "HDMI", "VGA", "RGB", "LED", "IPS", "FHD", "UHD", "QHD", "WQHD", "OLED", "ANC", "WIFI", "DPI"}


def _palavra_modelo(p):
    if any(ch.isdigit() for ch in p):
        return p.upper()  # código do modelo: KM5221W, 22B35HM23/57, G15
    letras = "".join(ch for ch in p if ch.isalpha())
    if len(letras) <= 2 or letras.upper() in SIGLAS_MODELO or (letras.isupper() and len(letras) <= 4):
        return p.upper()  # siglas: MX, HD, USB, e as digitadas em maiúsculas (IRL, PRO)
    i = next(k for k, ch in enumerate(p) if ch.isalpha())
    return p[:i] + p[i].upper() + p[i + 1:].lower()  # Inspiron, Ideapad, (Poly)


def padronizar_modelo(tipo, texto):
    """Devolve o nome no padrão do sistema ou levanta ErroInventario se faltar algo obrigatório."""
    texto = " ".join((texto or "").replace("’", "'").split())
    tamanho = ""
    if tipo == "Monitor":
        # sem a unidade, o número logo após a marca é o tamanho (ex.: LG 27 27UL500)
        texto = re.sub(r'^(\S+) (\d{2}(?:[.,]\d)?)(?= (?!pol\b|pol\.|polegadas?\b|["\'”″]))', r'\1 \2"', texto,
                       flags=re.I)
        achados = _RE_TAMANHO.findall(texto)
        if len(achados) != 1:
            raise ErroInventario('Para monitor, informe a marca, o tamanho da tela em polegadas e o modelo. '
                                 'Ex.: AOC 21,5" 22B35HM23/57 ou LG 24 pol 24MK430H.')
        inteiro, decimal = achados[0]
        tamanho = f'{inteiro},{decimal}"' if decimal and decimal != "0" else f'{inteiro}"'
        texto = " ".join(_RE_TAMANHO.sub(" ", texto).split())
    partes = texto.split(" ") if texto else []
    if len(partes) < 2:
        raise ErroInventario("Informe a marca e o modelo (ex.: LOGITECH M190).")
    marca, resto = partes[0].upper(), [_palavra_modelo(p) for p in partes[1:]]
    return " ".join([marca] + ([tamanho] if tamanho else []) + resto)


def cadastrar_modelo(tipo, modelo, por):
    tipo = (tipo or "").strip()
    if tipo not in TIPOS_CADASTRO:
        raise ErroInventario("Escolha o tipo de ativo ou acessório.")
    modelo = padronizar_modelo(tipo, modelo)
    if len(modelo) > 120:
        raise ErroInventario("Marca/modelo muito longo (máximo de 120 caracteres).")
    fixos = gerador.MODELOS.get(tipo, []) + MARCAS_PERIFERICO.get(tipo, [])
    with _trava:
        dados = ler()
        lista = dados.setdefault("modelos", [])
        ativos = [m for m in lista if not m.get("removido") and m["tipo"] == tipo]
        if _sem_acento(modelo) in {_sem_acento(x) for x in fixos + [m["modelo"] for m in ativos]}:
            raise ErroInventario(f"“{modelo}” já está na lista de {tipo}.")
        novo = {"id": _novo_id(), "tipo": tipo, "modelo": modelo, "em": _agora(), "por": por}
        lista.append(novo)
        _gravar(dados)
    return novo


def remover_modelo(id_, por):
    """Tira o modelo da lista de sugestões (fica guardado como removido; itens já cadastrados não mudam)."""
    with _trava:
        dados = ler()
        m = next((m for m in dados.get("modelos", []) if m["id"] == id_ and not m.get("removido")), None)
        if not m:
            raise ErroInventario("Modelo não encontrado.")
        m["removido"] = {"em": _agora(), "por": por}
        _gravar(dados)


def marcas_componente():
    """Sugestões de marca/modelo para RAM, SSD e placa de vídeo: lista fixa + o que já foi usado em upgrades."""
    marcas = {k: list(v) for k, v in MARCAS_COMPONENTE.items()}
    vistos = {k: {_sem_acento(m) for m in v} for k, v in marcas.items()}
    for c in ler()["colaboradores"].values():
        for u in c.get("upgrades", []):
            m = (u.get("componente") or {}).get("marca_modelo", "").strip()
            if u.get("upgrade") in marcas and m and _sem_acento(m) not in vistos[u["upgrade"]]:
                vistos[u["upgrade"]].add(_sem_acento(m))
                marcas[u["upgrade"]].append(m)
    return {k: sorted(v, key=_sem_acento) for k, v in marcas.items()}


# ---------------------------------------------------------------- planilhas (CSV para o Excel)
COLUNAS_IMPORTACAO = ["email", "tipo", "descricao", "marca_modelo", "patrimonio", "estado", "quantidade",
                      "desde", "obs"]


def _celula(v):
    """Evita fórmulas maliciosas ao abrir no Excel (=, +, -, @ no início da célula)."""
    v = "" if v is None else str(v)
    return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v


def _csv(linhas, cabecalho):
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow(cabecalho)
    for linha in linhas:
        w.writerow([_celula(v) for v in linha])
    return "﻿" + buf.getvalue()  # BOM: o Excel abre os acentos certos


def modelo_csv():
    return _csv([["fulano@empresa.com.br", "Notebook", "", "DELL Inspiron 15 3520", "ABC123", "Bom", "1",
                  "2024-03-01", ""],
                 ["fulano@empresa.com.br", "Mouse", "", "Logitech M90", "", "Bom", "1", "", ""],
                 ["fulano@empresa.com.br", "Outro", "Webcam", "Logitech C920", "", "Excelente (ou \"Como Novo\")",
                  "1", "", "comprada em 2023"]], COLUNAS_IMPORTACAO)


def exportar_csv(nomes):
    """Uma linha por item em posse. `nomes` = {id: (nome, email, setor)} vindo do Microsoft 365."""
    linhas = []
    for id_, c in ler()["colaboradores"].items():
        nome, email, setor = nomes.get(id_, (c.get("nome", ""), c.get("email", ""), ""))
        for i in c["itens"]:
            linhas.append([nome, email, setor, "Ativo" if i["categoria"] == "ativo" else "Acessório", nome_item(i),
                           i.get("marca_modelo", ""), i.get("patrimonio", ""), i.get("estado", ""),
                           i.get("quantidade", 1), i.get("desde", ""), i.get("obs", ""),
                           i.get("registrado_em", ""), i.get("registrado_por", "")])
    linhas.sort(key=lambda l: (_sem_acento(l[0]), l[3], l[4]))
    return _csv(linhas, ["Colaborador", "E-mail", "Setor", "Categoria", "Tipo", "Marca/Modelo", "Patrimônio/série",
                         "Estado", "Quantidade", "Em posse desde", "Observação", "Registrado em", "Registrado por"])


def exportar_trocas_csv(nomes):
    linhas = []
    for id_, c in ler()["colaboradores"].items():
        nome, email, _ = nomes.get(id_, (c.get("nome", ""), c.get("email", ""), ""))
        for t in c["trocas"]:
            m = MOTIVOS.get(t["motivo"], {})
            linhas.append([t.get("data", ""), nome, email, t.get("tipo", ""), m.get("rotulo", t["motivo"]),
                           dict(GRUPOS_MOTIVO).get(m.get("grupo"), ""), m.get("peso", 0), t.get("descricao", ""),
                           descrever(t["antigo"]), descrever(t["novo"]), t.get("por", "")])
    linhas.sort(key=lambda l: l[0], reverse=True)
    return _csv(linhas, ["Data", "Colaborador", "E-mail", "Tipo de ativo", "Motivo", "Grupo do motivo",
                         "Pontos tirados", "Descrição", "Item retirado", "Item entregue", "Registrado por"])


def exportar_upgrades_csv(nomes):
    linhas = []
    for id_, c in ler()["colaboradores"].items():
        nome, email, _ = nomes.get(id_, (c.get("nome", ""), c.get("email", ""), ""))
        for u in c.get("upgrades", []):
            m = MOTIVOS_UPGRADE.get(u["motivo"], {})
            linhas.append([u.get("data", ""), nome, email, UPGRADES.get(u["upgrade"], {}).get("rotulo", u["upgrade"]),
                           descrever(u.get("origem", {})), texto_upgrade(u), m.get("rotulo", u["motivo"]),
                           dict(GRUPOS_UPGRADE).get(m.get("grupo"), ""), u.get("descricao", ""), u.get("por", "")])
    linhas.sort(key=lambda l: l[0], reverse=True)
    return _csv(linhas, ["Data", "Colaborador", "E-mail", "Upgrade", "Equipamento de origem", "Resultado", "Motivo",
                         "Grupo do motivo", "Descrição", "Registrado por"])


def exportar_pilhas_csv(nomes):
    linhas = []
    for id_, c in ler()["colaboradores"].items():
        nome, email, setor = nomes.get(id_, (c.get("nome", ""), c.get("email", ""), ""))
        for p in c.get("pilhas", []):
            if p.get("cancelado"):
                continue
            linhas.append([p.get("data", ""), nome, email, setor, TIPOS_PILHA.get(p["tipo"], p["tipo"]),
                           p.get("quantidade", 0), p.get("equipamento", ""), p.get("obs", ""), p.get("por", "")])
    linhas.sort(key=lambda l: l[0], reverse=True)
    return _csv(linhas, ["Data", "Colaborador", "E-mail", "Setor", "Tipo de pilha", "Quantidade", "Equipamento",
                         "Observação", "Registrado por"])


def _tipo_planilha(texto):
    alvo = _sem_acento(texto)
    for t in TIPOS:
        if _sem_acento(t) == alvo:
            return t, ""
    sinonimos = {"note": "Notebook", "laptop": "Notebook", "computador": "Desktop", "cpu": "Desktop", "pc": "Desktop",
                 "tela": "Monitor", "fone": "Headset", "headphone": "Headset", "carregador notebook": "Carregador",
                 "fonte": "Carregador", "hub": "HUB USB", "kit mouse e teclado": "Kit Mouse e Teclado",
                 "kit": "Kit Mouse e Teclado", "vga": "Adaptador VGA"}
    if alvo in sinonimos:
        return sinonimos[alvo], ""
    return ("Outro", texto.strip()) if alvo else ("", "")


def _estado_planilha(texto):
    alvo = _sem_acento(texto)
    if not alvo:
        return ""
    for e in gerador.ESTADOS:
        if _sem_acento(e).startswith(alvo) or alvo.startswith(_sem_acento(e).split(" ")[0]):
            return e
    return {"usado": "Bom", "regular": "Bom", "otimo": "Excelente (ou \"Como Novo\")",
            "seminovo": "Excelente (ou \"Como Novo\")", "lacrado": "Novo (Lacrado)"}.get(alvo, texto)


def _data_planilha(texto):
    texto = (texto or "").strip()
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", texto)
    return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}" if m else texto


def ler_planilha(conteudo):
    """CSV (; ou ,) em bytes -> lista de dicts com as colunas de COLUNAS_IMPORTACAO."""
    try:
        texto = conteudo.decode("utf-8-sig")
    except UnicodeDecodeError:
        texto = conteudo.decode("cp1252", errors="replace")  # "CSV (separado por vírgulas)" do Excel em português
    if not texto.strip():
        raise ErroInventario("A planilha está vazia.")
    try:
        separador = csv.Sniffer().sniff(texto.split("\n", 1)[0], delimiters=";,\t").delimiter
    except csv.Error:
        separador = ";"
    leitor = csv.reader(io.StringIO(texto), delimiter=separador)
    cab = [_sem_acento(c).replace("/", "_").replace(" ", "_") for c in next(leitor, [])]
    apelidos = {"e-mail": "email", "modelo": "marca_modelo", "marca": "marca_modelo", "patrimonio_serie": "patrimonio",
                "serie": "patrimonio", "n_serie": "patrimonio", "estado_de_conservacao": "estado", "qtd": "quantidade",
                "data_de_entrega": "desde", "data_entrega": "desde", "observacao": "obs", "acessorio": "descricao"}
    cab = [apelidos.get(c, c) for c in cab]
    if "email" not in cab or "tipo" not in cab:
        raise ErroInventario("A planilha precisa das colunas “email” e “tipo”. Baixe o modelo de planilha.")
    linhas = []
    for n, valores in enumerate(leitor, 2):
        if not any(v.strip() for v in valores):
            continue
        if len(linhas) >= 2000:
            raise ErroInventario("Planilha grande demais: importe até 2000 linhas por vez.")
        linhas.append({"linha": n, **{c: (valores[i].strip() if i < len(valores) else "")
                                      for i, c in enumerate(cab) if c in COLUNAS_IMPORTACAO}})
    if not linhas:
        raise ErroInventario("A planilha não tem linhas de dados.")
    return linhas


def importar(linhas, contas, por, confirmar):
    """Confere (e, se confirmar, grava) as linhas da planilha.

    contas = {email minúsculo: (id, nome)} do Microsoft 365. Devolve uma lista com o resultado de cada
    linha ("ok", "aviso" ou "erro"). Só as linhas sem erro são gravadas; tudo ou nada por linha.
    """
    resultado = []
    with _trava:
        dados = ler()
        vistos = set()
        for ln in linhas:
            r = {"linha": ln["linha"], "email": ln.get("email", ""), "status": "ok", "msgs": []}
            resultado.append(r)
            conta = contas.get((ln.get("email") or "").strip().lower())
            if not conta:
                r.update(status="erro", msgs=["E-mail não encontrado entre as contas ativas do Microsoft 365."])
                continue
            r["nome"] = conta[1]
            tipo, descricao = _tipo_planilha(ln.get("tipo", ""))
            estado = _estado_planilha(ln.get("estado", ""))
            if not estado:
                estado = "Bom"
                r["msgs"].append("Estado não informado: assumido “Bom”.")
            if tipo == "Outro" and not ln.get("descricao"):
                r["msgs"].append(f"Tipo “{ln.get('tipo')}” não reconhecido: entra como acessório “Outro”.")
            campos = {**ln, "tipo": tipo, "descricao": ln.get("descricao") or descricao, "estado": estado,
                      "desde": _data_planilha(ln.get("desde")), "quantidade": ln.get("quantidade") or "1"}
            try:
                item = validar_item(campos)
                _conferir_patrimonio(dados, item)
                chave = _chave_patrimonio(item["patrimonio"])
                if chave and chave in vistos:
                    raise ErroInventario(f"Patrimônio/série {item['patrimonio']} repetido na planilha.")
                if chave:
                    vistos.add(chave)
            except ErroInventario as e:
                r.update(status="erro", msgs=[str(e)] + r["msgs"])
                continue
            if r["msgs"]:
                r["status"] = "aviso"
            r["item"] = descrever(item)
            if confirmar:
                c = _registro(dados, conta[0], conta[1], ln["email"].strip().lower())
                item.update(id=_novo_id(), registrado_em=_agora(), registrado_por=por)
                c["itens"].append(item)
                if c.get("situacao") in SEM_ATIVOS:
                    c["situacao"] = "normal"
                _evento(c, por, "importacao", f"Importado da planilha (linha {ln['linha']}): {descrever(item)}")
        if confirmar and any(r["status"] != "erro" for r in resultado):
            _gravar(dados)
    return resultado
