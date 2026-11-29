"""Dados do colaborador a partir do Microsoft 365 (Entra ID), pelo Microsoft Graph.

Usa o mesmo aplicativo do envio de e-mail (variáveis GRAPH_* no .env), com a permissão de aplicativo
User.Read.All. Traz nome, e-mail, telefone, endereço e data de início; CPF e RG NÃO ficam no diretório
e continuam sendo digitados no formulário.

Campos do M365 ("Gerenciar informações de contato") -> formulário:
  givenName + surname -> nome      mobilePhone (ou businessPhones) -> telefone
  streetAddress "Rua X, 123, Apto 4" -> rua, número e complemento
  postalCode -> CEP (a BrasilAPI completa bairro e UF)      city / state -> cidade / UF
  employeeHireDate (Entra > Propriedades > Informações do trabalho) -> início na empresa
"""

import os
import re
import time
import unicodedata
import urllib.parse
import urllib.request

import cep
import gerador
import liberacao

GRAPH = "https://graph.microsoft.com/v1.0"
RE_ID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
CAMPOS = ("id,displayName,givenName,surname,mail,userPrincipalName,mobilePhone,businessPhones,"
          "streetAddress,city,state,postalCode,employeeHireDate")

# Estado por extenso (como costuma ser digitado no M365) -> UF
ESTADOS = {
    "acre": "AC", "alagoas": "AL", "amapa": "AP", "amazonas": "AM", "bahia": "BA", "ceara": "CE",
    "distrito federal": "DF", "espirito santo": "ES", "goias": "GO", "maranhao": "MA", "mato grosso": "MT",
    "mato grosso do sul": "MS", "minas gerais": "MG", "para": "PA", "paraiba": "PB", "parana": "PR",
    "pernambuco": "PE", "piaui": "PI", "rio de janeiro": "RJ", "rio grande do norte": "RN",
    "rio grande do sul": "RS", "rondonia": "RO", "roraima": "RR", "santa catarina": "SC", "sao paulo": "SP",
    "sergipe": "SE", "tocantins": "TO",
}


class ErroDiretorio(Exception):
    pass


def _get(caminho, params):
    return _get_url(f"{GRAPH}{caminho}?{urllib.parse.urlencode(params, quote_via=urllib.parse.quote)}")


def _get_url(url):
    if not url.startswith(GRAPH + "/"):  # o @odata.nextLink vem da Microsoft, mas só seguimos para o Graph
        raise ErroDiretorio("Endereço de paginação inesperado do Microsoft Graph.")
    cfg = liberacao._graph_config()
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {liberacao._token_graph(cfg)}",
                                               "ConsistencyLevel": "eventual"})  # exigido pelo $search
    try:
        return liberacao._chamar(req, "recusou a consulta ao diretório")[1]
    except liberacao.ErroLiberacao as e:
        if "HTTP 403" in str(e):
            raise ErroDiretorio("O aplicativo não tem permissão para ler o diretório (User.Read.All). "
                                "Fale com o administrador.") from e
        raise ErroDiretorio(str(e)) from e


def _nome(u):
    """Nome completo: o displayName da Empresa vem como "Carlos | Empresa Exemplo"."""
    nome = " ".join(p for p in (u.get("givenName"), u.get("surname")) if p)
    return (nome or (u.get("displayName") or "").split("|")[0]).strip()


def buscar(texto):
    """Contas ativas cujo nome, sobrenome ou e-mail começa com o texto (até 10)."""
    texto = re.sub(r'["\\]', "", texto or "").strip()[:60]
    if len(texto) < 2:
        return []
    r = _get("/users", {
        "$search": " OR ".join(f'"{c}:{texto}"' for c in ("displayName", "givenName", "surname", "mail")),
        "$filter": "accountEnabled eq true and userType eq 'Member'",
        "$select": "id,displayName,givenName,surname,mail,userPrincipalName",
        "$top": "10", "$count": "true",
    })
    return [{"id": u["id"], "nome": _nome(u), "email": u.get("mail") or u.get("userPrincipalName") or ""}
            for u in r.get("value", [])]


_cache_todos = {"lista": None, "em": 0.0}
VALIDADE_CACHE_SEG = 600

# Contas licenciadas que são de setores, não de pessoas (parte do e-mail antes do @). O campo "Departamento"
# está vazio no M365 e algumas pessoas também não têm sobrenome, por isso a lista é explícita.
# Novas caixas de setor: acrescente em CONTAS_DEPARTAMENTO no .env (separadas por vírgula).
CONTAS_DEPARTAMENTO = {
    "attcorp", "backoffice", "comercial", "consultoriarh", "emergencial", "faturamento", "financeiro.corporativo",
    "financeiro.lazer", "marketing", "naoresponda", "recepcao", "rodoviario", "suporte", "ti",
}


def _conta_departamento(email):
    extras = {c.strip().lower().split("@")[0] for c in os.environ.get("CONTAS_DEPARTAMENTO", "").split(",") if c.strip()}
    return email.lower().split("@")[0] in CONTAS_DEPARTAMENTO | extras


def listar_todos(atualizar=False):
    """Colaboradores com licença ativa no M365, sem as contas de setor (tela Controle de ativos), por 10 minutos."""
    if not atualizar and _cache_todos["lista"] is not None and time.time() - _cache_todos["em"] < VALIDADE_CACHE_SEG:
        return _cache_todos["lista"]
    r = _get("/users", {
        "$filter": "accountEnabled eq true and userType eq 'Member' and assignedLicenses/$count ne 0",
        "$select": "id,displayName,givenName,surname,mail,userPrincipalName,department,jobTitle,employeeHireDate",
        "$top": "999", "$count": "true",
    })
    contas = list(r.get("value", []))
    for _ in range(50):  # até ~50 mil contas; evita laço infinito se a Microsoft repetir o link
        proximo = r.get("@odata.nextLink")
        if not proximo:
            break
        r = _get_url(proximo)
        contas += r.get("value", [])
    lista = sorted(({"id": u["id"], "nome": _nome(u), "email": u.get("mail") or u.get("userPrincipalName") or "",
                     "setor": (u.get("department") or "").strip(), "cargo": (u.get("jobTitle") or "").strip(),
                     "inicio": (u.get("employeeHireDate") or "")[:10]}
                    for u in contas if not _conta_departamento(u.get("mail") or u.get("userPrincipalName") or "")),
                   key=lambda c: _sem_acento(c["nome"]))
    _cache_todos.update(lista=lista, em=time.time())
    return lista


def _sem_acento(s):
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower().strip()


def _uf(estado):
    e = (estado or "").strip()
    if e.upper() in gerador.UFS:
        return e.upper()
    return ESTADOS.get(_sem_acento(e), "")


def _telefone(u):
    d = re.sub(r"\D", "", u.get("mobilePhone") or next(iter(u.get("businessPhones") or []), ""))
    if d.startswith("55") and len(d) in (12, 13):
        d = d[2:]
    d = d[-11:]
    if len(d) < 10:
        return d
    return f"({d[:2]}) {d[2:-4]}-{d[-4:]}"  # mesmo formato da máscara do formulário


_NUMERO = r"(?:n[º°o.]*\s*)?(\d+[A-Za-z]?|s/?n)\b"
# Início do complemento quando não há vírgula: "Rua X 123 Apto 4", "Rua X nº 123 - Bloco B"
_COMPLEMENTO = (r"(?:ap(?:to|t|artamento)?|bl(?:oco|c)?|casa|cs|cond(?:om[ií]nio)?|torre|sala|sl|lote|lt|"
                r"quadra|qd|andar|conj(?:unto)?|ed(?:if[ií]cio)?|res(?:idencial)?|fundos|frente|loja)\b")


def _numero(n):
    return "S/N" if n.lower().replace("/", "") == "sn" else n


def separar_endereco(texto):
    """ "Rua X, 123, Apto 4" -> (rua, número, complemento).

    Sem vírgula depois da rua, aceita o número seguido de um complemento conhecido (apto, bloco, casa...):
    "Rua X 123 Apto 4". Assim o 4 do apartamento não é confundido com o número da casa.
    """
    texto = re.sub(r"\s+", " ", texto or "").strip()
    rua, resto = (p.strip() for p in texto.split(",", 1)) if "," in texto else (texto, "")
    m = re.match(rf"^{_NUMERO}\s*[-,]?\s*(.*)$", resto, re.I)
    if m:
        return rua, _numero(m.group(1)), m.group(2).strip(" ,-")
    m = re.match(rf"^(.*?\D)\s+{_NUMERO}\s*-?\s*({_COMPLEMENTO}.*)?$", rua, re.I)
    if m and not re.search(rf"\b{_COMPLEMENTO}\.?$", m.group(1), re.I):  # "Casa 2" não é número
        complemento = ", ".join(p for p in ((m.group(3) or "").strip(" -"), resto) if p)
        return m.group(1).strip(" -"), _numero(m.group(2)), complemento
    return rua, "", resto


def colaborador(id_):
    """Campos do formulário (menos CPF e RG) para a conta escolhida."""
    if not RE_ID.match(id_ or ""):
        raise ValueError("Colaborador inválido.")
    u = _get(f"/users/{id_}", {"$select": CAMPOS})
    rua, numero, complemento = separar_endereco(u.get("streetAddress"))
    dados = {
        "nome": _nome(u), "email": u.get("mail") or u.get("userPrincipalName") or "",
        "telefone": _telefone(u), "cep": "", "logradouro": rua, "numero": numero, "complemento": complemento,
        "bairro": "", "cidade": (u.get("city") or "").strip(), "uf": _uf(u.get("state")),
        "data_inicio": (u.get("employeeHireDate") or "")[:10],
    }
    d = re.sub(r"\D", "", u.get("postalCode") or "")
    if len(d) == 8:
        dados["cep"] = f"{d[:5]}-{d[5:]}"
        try:  # bairro e UF não existem (ou costumam faltar) no M365: completa pelo CEP
            end = cep.consultar(d)
            for k in ("logradouro", "bairro", "cidade", "uf"):
                dados[k] = dados[k] or end[k]
        except (ValueError, LookupError, RuntimeError):
            pass
    return dados
