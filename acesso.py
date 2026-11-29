"""Login do site: e-mail + senha + código de 6 dígitos enviado por e-mail (sai de suporte@empresa.com.br).

Fluxos:
  - Entrar: e-mail e senha corretos -> código por e-mail -> sessão de 8 horas.
  - Primeiro acesso / esqueci a senha: e-mail -> código por e-mail -> nova senha.

  - Link por e-mail (tela Usuários): o administrador convida um usuário novo ou manda a redefinição de senha;
    o link vale por algumas horas, serve uma vez só e leva direto à tela de criar a senha.

Usuários: a lista fica em saida/acesso/usuarios.json e é mantida na tela "Usuários" (só administradores):
incluir, editar nome/perfil/permissão, inativar e reativar. Ninguém é apagado: inativo não entra e as sessões
caem na hora. USUARIOS_INICIAIS só vale como ponto de partida (primeira instalação). As senhas ficam com hash
(scrypt), dentro do volume do Docker, e entram no mesmo backup dos termos. Trocar a senha encerra as sessões
abertas daquele usuário em outros navegadores.
"""

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from collections.abc import MutableMapping
from datetime import datetime

from werkzeug.security import check_password_hash, generate_password_hash

import configuracao
import liberacao

# Ponto de partida da lista de usuários. Depois, tudo é feito na tela "Usuários" e fica gravado em usuarios.json.
USUARIOS_INICIAIS = {
    "ana.silva@empresa.com.br": {"nome": "Ana Silva"},
    "carlos.lima@empresa.com.br": {"nome": "Carlos Lima", "perfil": "admin"},
    "bruno.costa@empresa.com.br": {"nome": "Bruno Costa"},
    "diego.santos@empresa.com.br": {"nome": "Diego Santos"},
}
PERFIS = {"admin": "Administrador", "usuario": "Usuário"}
DOMINIOS_PADRAO = ("empresa.com.br",)  # só e-mails da empresa podem ser incluídos (DOMINIOS_USUARIOS no .env amplia)
VALIDADE_LINK_HORAS = {"convite": 72, "redefinicao": 24}
RE_EMAIL = re.compile(r"^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$")

PASTA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "saida", "acesso")
ARQ_USUARIOS = os.path.join(PASTA, "usuarios.json")

SENHA_MIN = 10
VALIDADE_SEG = 10 * 60          # o código vale 10 minutos
MAX_TENTATIVAS_CODIGO = 5       # depois disso é preciso pedir outro código
INTERVALO_REENVIO_SEG = 60      # evita disparar vários e-mails seguidos
MAX_ERROS_SENHA = 5             # senhas erradas seguidas, do MESMO computador (IP), antes do bloqueio
MAX_ERROS_CONTA = 25            # de qualquer IP somados (ataque distribuído): bloqueia a conta para todos
BLOQUEIO_SEG = 15 * 60

_codigos = {}   # (finalidade, e-mail) -> {"hash", "expira", "tentativas", "enviado"}
# Bloqueio por (e-mail, IP): quem erra a senha de outra pessoa trava só o próprio computador, não a vítima.
_erros = {}         # (e-mail, ip) -> {"n", "ate"}
_erros_conta = {}   # e-mail -> {"n", "ate"}
_trava = threading.Lock()
# compara com um hash qualquer quando o e-mail não existe, para o tempo de resposta não denunciar isso
_HASH_FALSO = generate_password_hash(secrets.token_hex(16))


class ErroAcesso(Exception):
    pass


def normalizar(email):
    return (email or "").strip().lower()


def permitido(email):
    return normalizar(email) in USUARIOS


def nome(email):
    u = cadastro().get(normalizar(email))
    return u["nome"] if u else email


def e_admin(email):
    u = cadastro().get(normalizar(email))
    return bool(u and u["ativo"] and u["perfil"] == "admin")


def pode_ver_termos(email):
    """Dados pessoais: abrir PDF de termo, termo anexado e exportar CSV com dados de colaboradores.

    Administrador sempre pode; os demais, só com a permissão marcada na tela Usuários. Quem já existia antes
    desta permissão continua podendo (registro sem o campo = sim); usuário novo nasce sem ela.
    """
    u = cadastro().get(normalizar(email))
    return bool(u and u["ativo"] and (u["perfil"] == "admin" or u["pode_ver_termos"]))


def pode_liberar(email):
    """Permissão de liberar comparativos pendentes (marcada por usuário na tela Usuários)."""
    u = cadastro().get(normalizar(email))
    return bool(u and u["ativo"] and u["libera_comparativo"])


def chave_sessao():
    """Chave que assina o cookie de sessão.

    Produção (MODO_PRODUCAO=true): SECRET_KEY é obrigatória, com 32+ caracteres; sem ela o sistema não sobe.
    Desenvolvimento: SECRET_KEY do .env ou, sem ela, uma chave gerada uma vez em saida/acesso/chave_sessao
    (permissão 600), com aviso no console.
    """
    valor = (os.environ.get("SECRET_KEY") or "").strip()
    if configuracao.modo_producao():
        problema = configuracao.validar_secret_key(valor)
        if problema:
            raise configuracao.ErroConfiguracao(problema)
        return valor
    if valor:
        return valor
    os.makedirs(PASTA, exist_ok=True)
    caminho = os.path.join(PASTA, "chave_sessao")
    if not os.path.exists(caminho):
        fd = os.open(caminho, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(secrets.token_urlsafe(48))
    elif os.name != "nt":
        os.chmod(caminho, 0o600)  # chave gerada por versões anteriores ficava legível pelo grupo
    print("[CONFIG] AVISO: SECRET_KEY vazia; usando a chave de desenvolvimento em saida/acesso/chave_sessao. "
          "Em produção (MODO_PRODUCAO=true) a SECRET_KEY é obrigatória.", flush=True)
    with open(caminho, encoding="utf-8") as f:
        return f.read().strip()


# ---------------------------------------------------------------- cadastro de usuários
_cache = {"chave": None, "dados": None}


def _ler_usuarios():
    try:
        with open(ARQ_USUARIOS, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def _gravar_usuarios(dados):
    os.makedirs(os.path.dirname(ARQ_USUARIOS), exist_ok=True)
    tmp = ARQ_USUARIOS + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=2)
    os.replace(tmp, ARQ_USUARIOS)
    _cache["chave"] = None


def _agora_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def cadastro():
    """Todos os usuários (ativos e inativos): e-mail -> dados prontos para uso. O arquivo vence o ponto de partida."""
    try:
        st = os.stat(ARQ_USUARIOS)
        chave = (ARQ_USUARIOS, st.st_mtime_ns, st.st_size)
    except FileNotFoundError:
        chave = (ARQ_USUARIOS, None, None)
    if _cache["chave"] == chave and _cache["dados"] is not None:
        return _cache["dados"]
    arquivo = _ler_usuarios()
    dados = {}
    for email in list(USUARIOS_INICIAIS) + [e for e in arquivo if e not in USUARIOS_INICIAIS]:
        base = USUARIOS_INICIAIS.get(email, {})
        r = {**base, **arquivo.get(email, {})}
        reset = r.get("reset") or {}
        dados[email] = {
            "email": email,
            "nome": r.get("nome") or email,
            "perfil": r.get("perfil") if r.get("perfil") in PERFIS else "usuario",
            "ativo": r.get("ativo", True) is not False,
            "libera_comparativo": r.get("libera_comparativo", email in liberacao.RESPONSAVEIS) is True,
            # sem o campo (cadastrado antes desta permissão) = mantém o acesso que já tinha
            "pode_ver_termos": r.get("pode_ver_termos", True) is True,
            "senha": bool(r.get("hash")),
            "versao": r.get("versao"),
            "alterada_em": r.get("alterada_em", ""),
            "ultimo_acesso": r.get("ultimo_acesso", ""),
            "criado_em": r.get("criado_em", ""), "criado_por": r.get("criado_por", ""),
            "inativado_em": r.get("inativado_em", ""), "inativado_por": r.get("inativado_por", ""),
            "link_tipo": reset.get("tipo", "") if reset.get("expira", 0) > time.time() else "",
            "link_expira": reset.get("expira", 0) if reset.get("expira", 0) > time.time() else 0,
        }
    _cache.update(chave=chave, dados=dados)
    return dados


class _Ativos(MutableMapping):
    """USUARIOS: e-mail -> nome de quem pode entrar agora (só ativos). Lido do cadastro a cada uso."""

    def _ativos(self):
        return {e: u["nome"] for e, u in cadastro().items() if u["ativo"]}

    def __getitem__(self, email):
        return self._ativos()[normalizar(email)]

    def __contains__(self, email):
        return isinstance(email, str) and normalizar(email) in self._ativos()

    def __iter__(self):
        return iter(self._ativos())

    def __len__(self):
        return len(self._ativos())

    def __setitem__(self, email, nome_exibido):  # atalho (usado nos testes): inclui ou renomeia
        email = normalizar(email)
        if email in cadastro():
            editar(email, {"nome": nome_exibido}, "sistema")
        else:
            incluir({"email": email, "nome": nome_exibido}, "sistema")

    def __delitem__(self, email):
        definir_ativo(email, False, "sistema")


USUARIOS = _Ativos()


def _dominios():
    extras = [d.strip().lower().lstrip("@") for d in os.environ.get("DOMINIOS_USUARIOS", "").split(",") if d.strip()]
    return tuple(DOMINIOS_PADRAO) + tuple(extras)


def _validar_dados(c, novo):
    nome_ = " ".join(str(c.get("nome") or "").split())[:80]
    if len(nome_) < 3:
        raise ErroAcesso("Informe o nome da pessoa (pelo menos 3 letras).")
    perfil = c.get("perfil") or "usuario"
    if perfil not in PERFIS:
        raise ErroAcesso("Perfil inválido.")
    v = {"nome": nome_, "perfil": perfil, "libera_comparativo": c.get("libera_comparativo") is True,
         "pode_ver_termos": c.get("pode_ver_termos") is True}
    if novo:
        email = normalizar(c.get("email"))
        if not RE_EMAIL.match(email):
            raise ErroAcesso("Informe um e-mail válido.")
        if email.split("@", 1)[1] not in _dominios():
            raise ErroAcesso(f"Só e-mails da empresa ({', '.join('@' + d for d in _dominios())}) podem ter acesso.")
        v["email"] = email
    return v


def _admins_ativos(dados):
    return [e for e, u in dados.items() if u["ativo"] and u["perfil"] == "admin"]


def incluir(c, por):
    """Novo usuário (ativo, sem senha: ele cria a senha pelo convite ou pelo "Primeiro acesso")."""
    v = _validar_dados(c, novo=True)
    with _trava:
        if v["email"] in cadastro():
            u = cadastro()[v["email"]]
            raise ErroAcesso("Este e-mail já está cadastrado" + (" (inativo: use Reativar)." if not u["ativo"] else "."))
        dados = _ler_usuarios()
        dados[v["email"]] = {"nome": v["nome"], "perfil": v["perfil"], "libera_comparativo": v["libera_comparativo"],
                             "pode_ver_termos": v["pode_ver_termos"], "ativo": True,
                             "criado_em": _agora_iso(), "criado_por": por}
        _gravar_usuarios(dados)
    return cadastro()[v["email"]]


def editar(email, c, por):
    """Nome, perfil e permissões (liberar comparativos; ver termos e dados pessoais). O e-mail não muda
    (é a identidade e está na auditoria)."""
    email = normalizar(email)
    with _trava:
        atual = cadastro().get(email)
        if not atual:
            raise ErroAcesso("Usuário não encontrado.")
        v = _validar_dados({"perfil": atual["perfil"], "libera_comparativo": atual["libera_comparativo"],
                            "pode_ver_termos": atual["pode_ver_termos"], **c}, novo=False)
        if atual["perfil"] == "admin" and v["perfil"] != "admin" and _admins_ativos(cadastro()) == [email]:
            raise ErroAcesso("Este é o único administrador ativo: promova outra pessoa antes de mudar o perfil dele.")
        mudancas = {k: {"de": atual[k], "para": v[k]}
                    for k in ("nome", "perfil", "libera_comparativo", "pode_ver_termos") if atual[k] != v[k]}
        if mudancas:
            dados = _ler_usuarios()
            dados.setdefault(email, {}).update(nome=v["nome"], perfil=v["perfil"],
                                               libera_comparativo=v["libera_comparativo"],
                                               pode_ver_termos=v["pode_ver_termos"],
                                               alterado_em=_agora_iso(), alterado_por=por)
            _gravar_usuarios(dados)
    return mudancas


def definir_ativo(email, ativo, por):
    """Inativa (não entra mais; sessões caem na hora) ou reativa. Nada é apagado."""
    email = normalizar(email)
    with _trava:
        atual = cadastro().get(email)
        if not atual:
            raise ErroAcesso("Usuário não encontrado.")
        if atual["ativo"] == ativo:
            raise ErroAcesso("O usuário já está " + ("ativo." if ativo else "inativo."))
        if not ativo and email == normalizar(por):
            raise ErroAcesso("Você não pode inativar o seu próprio usuário.")
        if not ativo and atual["perfil"] == "admin" and _admins_ativos(cadastro()) == [email]:
            raise ErroAcesso("Este é o único administrador ativo: promova outra pessoa antes de inativá-lo.")
        dados = _ler_usuarios()
        r = dados.setdefault(email, {})
        r["ativo"] = ativo
        r["versao"] = (r.get("versao") or 0) + 1  # derruba as sessões abertas
        r.pop("reset", None)
        if ativo:
            r.update(reativado_em=_agora_iso(), reativado_por=por)
        else:
            r.update(inativado_em=_agora_iso(), inativado_por=por)
        _gravar_usuarios(dados)
        _limpar_erros(email)


def registrar_acesso(email):
    email = normalizar(email)
    with _trava:
        dados = _ler_usuarios()
        dados.setdefault(email, {})["ultimo_acesso"] = _agora_iso()
        _gravar_usuarios(dados)


# ---------------------------------------------------------------- link de convite / redefinição de senha
def gerar_link(email, tipo, por, bloquear_senha=False):
    """Cria o token do link (só o hash fica gravado). bloquear_senha: a senha atual deixa de valer e as sessões caem."""
    email = normalizar(email)
    if tipo not in VALIDADE_LINK_HORAS:
        raise ErroAcesso("Tipo de link inválido.")
    with _trava:
        u = cadastro().get(email)
        if not u or not u["ativo"]:
            raise ErroAcesso("Usuário não encontrado ou inativo.")
        token = secrets.token_urlsafe(32)
        dados = _ler_usuarios()
        r = dados.setdefault(email, {})
        r["reset"] = {"hash": _hash(token), "tipo": tipo, "por": por, "criado_em": _agora_iso(),
                      "expira": time.time() + VALIDADE_LINK_HORAS[tipo] * 3600}
        if bloquear_senha:
            r.pop("hash", None)
            r["versao"] = (r.get("versao") or 0) + 1
        _gravar_usuarios(dados)
    return token


def dono_do_link(token):
    """E-mail do usuário dono do link válido, ou ErroAcesso."""
    alvo = _hash(token or "")
    for email, r in _ler_usuarios().items():
        reset = r.get("reset") or {}
        if reset.get("hash") and hmac.compare_digest(reset["hash"], alvo):
            if reset.get("expira", 0) < time.time():
                raise ErroAcesso("Este link venceu. Peça um novo ao administrador ou use “Primeiro acesso ou esqueci minha senha”.")
            if not permitido(email):
                break
            return email
    raise ErroAcesso("Link inválido ou já usado. Peça um novo ao administrador ou use “Primeiro acesso ou esqueci minha senha”.")


def usar_link(token, senha, confirmacao):
    email = dono_do_link(token)
    validar_senha(senha, confirmacao)
    definir_senha(email, senha)  # também apaga o link (uso único)
    return email


def enviar_link(email, tipo, link, por_nome):
    """E-mail com o link (sai de suporte@)."""
    email = normalizar(email)
    primeiro = nome(email).split()[0]
    horas = VALIDADE_LINK_HORAS[tipo]
    if tipo == "convite":
        assunto = "Seu acesso ao Sistema de Termos da Empresa"
        corpo = (f"Olá, {primeiro}.\n\n{por_nome} liberou o seu acesso ao Sistema de Termos (entrega e devolução de "
                 f"ativos de TI).\n\nPara criar a sua senha, abra o link abaixo (vale por {horas} horas e pode ser usado "
                 f"uma vez):\n\n    {link}\n\nDepois, entre com o seu e-mail e a senha; a cada login enviamos um código "
                 "de confirmação para este e-mail.")
    else:
        assunto = "Redefinição da sua senha do Sistema de Termos"
        corpo = (f"Olá, {primeiro}.\n\n{por_nome} enviou um link para você redefinir a sua senha do Sistema de Termos."
                 f"\n\nAbra o link abaixo (vale por {horas} horas e pode ser usado uma vez):\n\n    {link}")
    try:
        liberacao.enviar_email(email, assunto, corpo + "\n\nSe você não esperava este e-mail, ignore-o e avise o time "
                                                       "de tecnologia.\n\nSistema de Termos · Empresa")
    except liberacao.ErroLiberacao as e:
        raise ErroAcesso(str(e)) from e
    return liberacao.mascarar(email)


# ---------------------------------------------------------------- senhas


def versao(email):
    """Muda a cada troca de senha; a sessão guarda a versão e cai quando ela muda."""
    return _ler_usuarios().get(normalizar(email), {}).get("versao")


def sessao_valida(email, versao_sessao):
    return permitido(email) and versao_sessao is not None and versao(email) == versao_sessao


def validar_senha(senha, confirmacao):
    if len(senha) < SENHA_MIN:
        raise ErroAcesso(f"A senha precisa ter pelo menos {SENHA_MIN} caracteres.")
    if not any(c.isalpha() for c in senha) or not any(c.isdigit() for c in senha):
        raise ErroAcesso("A senha precisa ter letras e números.")
    if senha != confirmacao:
        raise ErroAcesso("As duas senhas não são iguais.")


def definir_senha(email, senha):
    """Grava a nova senha (mantém nome, perfil etc.), apaga link pendente e derruba as outras sessões."""
    email = normalizar(email)
    with _trava:
        dados = _ler_usuarios()
        r = dados.setdefault(email, {})
        r.update(hash=generate_password_hash(senha), versao=(r.get("versao") or 0) + 1, alterada_em=_agora_iso())
        r.pop("reset", None)
        _gravar_usuarios(dados)
        _limpar_erros(email)
    return r["versao"]


def trocar_senha(email, atual, nova, confirmacao):
    """Minha conta: confere a senha atual antes de trocar. Devolve a nova versão (a sessão atual continua)."""
    email = normalizar(email)
    registro = _ler_usuarios().get(email) or {}
    if not registro.get("hash") or not check_password_hash(registro["hash"], atual or ""):
        raise ErroAcesso("A senha atual não confere.")
    validar_senha(nova or "", confirmacao or "")
    if check_password_hash(registro["hash"], nova):
        raise ErroAcesso("A nova senha precisa ser diferente da atual.")
    return definir_senha(email, nova)


class ErroBloqueio(ErroAcesso):
    """Login recusado por bloqueio. `novo` = o bloqueio começou agora; `escopo` = "ip" ou "conta"."""

    def __init__(self, msg, novo=False, escopo="ip"):
        super().__init__(msg)
        self.novo, self.escopo = novo, escopo


def _limpar_erros(email):
    """Senha nova, conta reativada etc.: zera os bloqueios do e-mail em todos os IPs. Chamar com _trava."""
    for chave in [k for k in _erros if k[0] == email]:
        _erros.pop(chave, None)
    _erros_conta.pop(email, None)


def _msg_bloqueio(ate):
    falta = int((ate - time.time()) // 60) + 1
    return f"Muitas tentativas erradas. Tente de novo em {falta} min ou redefina a senha."


def autenticar(email, senha, ip=""):
    """Confere e-mail e senha. Mensagem única para e-mail ou senha errados.

    Bloqueio: 5 erros do mesmo IP travam aquele e-mail SÓ para aquele IP por 15 min (um atacante não tranca a
    conta da vítima, que continua entrando do próprio computador); 25 erros somados de vários IPs travam a
    conta para todos (ataque distribuído). Quem já tem sessão aberta não é afetado em nenhum caso.
    """
    email = normalizar(email)
    agora = time.time()
    with _trava:
        for e, escopo in ((_erros.get((email, ip)), "ip"), (_erros_conta.get(email), "conta")):
            if e and e["ate"] > agora:
                raise ErroBloqueio(_msg_bloqueio(e["ate"]), escopo=escopo)
    registro = _ler_usuarios().get(email) if email in USUARIOS else None
    registro = registro if registro and registro.get("hash") else None  # cadastrado, mas ainda sem senha
    ok = check_password_hash(registro["hash"] if registro else _HASH_FALSO, senha or "")
    if not (ok and registro):
        novo = None
        with _trava:
            e = _erros.setdefault((email, ip), {"n": 0, "ate": 0})
            conta = _erros_conta.setdefault(email, {"n": 0, "ate": 0})
            e["n"] += 1
            conta["n"] += 1
            if e["n"] >= MAX_ERROS_SENHA:
                e.update(n=0, ate=agora + BLOQUEIO_SEG)
                novo = "ip"
            if conta["n"] >= MAX_ERROS_CONTA:
                conta.update(n=0, ate=agora + BLOQUEIO_SEG)
                novo = "conta"
        if email in USUARIOS and not registro:
            msg = "Este e-mail ainda não tem senha. Use “Primeiro acesso ou esqueci minha senha”."
        else:
            msg = "E-mail ou senha incorretos."
        if novo:  # mesma mensagem de antes nesta tentativa; o bloqueio vale a partir da próxima
            raise ErroBloqueio(msg, novo=True, escopo=novo)
        raise ErroAcesso(msg)
    with _trava:
        _erros.pop((email, ip), None)
        conta = _erros_conta.get(email)
        if conta and conta["ate"] <= agora:
            _erros_conta.pop(email, None)
    return email


# ---------------------------------------------------------------- código por e-mail
def _hash(codigo):
    return hashlib.sha256(codigo.encode()).hexdigest()


TEXTOS = {
    "login": ("Código de acesso: {codigo}",
              "Seu código para entrar no Sistema de Termos é:"),
    "senha": ("Código para criar sua senha: {codigo}",
              "Seu código para criar ou redefinir a senha do Sistema de Termos é:"),
    "excluir_termo": ("Código para EXCLUIR um termo: {codigo}",
                      "Você pediu a exclusão definitiva de um termo. Para confirmar, use o código:"),
    "excluir_estoque": ("Código para EXCLUIR um item do estoque: {codigo}",
                        "Você pediu a exclusão definitiva de um item do estoque. Para confirmar, use o código:"),
}


def _conferir_intervalo(chave, agora):
    """Recusa pedir outro código antes de INTERVALO_REENVIO_SEG (evita disparar vários e-mails seguidos)."""
    with _trava:
        anterior = _codigos.get(chave)
        if anterior and agora - anterior["enviado"] < INTERVALO_REENVIO_SEG:
            falta = int(INTERVALO_REENVIO_SEG - (agora - anterior["enviado"])) + 1
            raise ErroAcesso(f"Um código acabou de ser enviado. Aguarde {falta} s para pedir outro.")


def simular_codigo(finalidade, email):
    """E-mail SEM acesso no "esqueci a senha": nada é enviado, mas guarda um código aleatório que ninguém recebe.

    Assim a tela seguinte, o reenvio (mesmo intervalo) e a conferência ("Código incorreto. Restam N...") respondem
    igual a um e-mail com acesso e a tela não revela quem tem acesso. Devolve o e-mail mascarado, como enviar_codigo."""
    email = normalizar(email)
    chave, agora = (finalidade, email), time.time()
    _conferir_intervalo(chave, agora)
    with _trava:
        _codigos[chave] = {"hash": _hash(secrets.token_hex(16)), "expira": agora + VALIDADE_SEG, "tentativas": 0,
                           "enviado": agora}
    return liberacao.mascarar(email)


def enviar_codigo(finalidade, email, detalhe=""):
    """Gera e envia o código. Devolve o e-mail mascarado para a tela.

    finalidade: "login", "senha" ou "excluir_termo:<termo>" ou "excluir_estoque:<item>" (o sufixo prende o código àquele alvo)."""
    email = normalizar(email)
    if email not in USUARIOS:
        raise ErroAcesso("E-mail sem acesso ao sistema.")
    chave, agora = (finalidade, email), time.time()
    _conferir_intervalo(chave, agora)
    codigo = f"{secrets.randbelow(10**6):06d}"
    assunto, frase = TEXTOS[finalidade.split(":", 1)[0]]
    try:
        liberacao.enviar_email(
            email, assunto.format(codigo=codigo),
            f"Olá, {USUARIOS[email].split()[0]}.\n\n{frase}\n\n    {codigo}\n\n{detalhe + chr(10) * 2 if detalhe else ''}"
            f"Ele vale por {VALIDADE_SEG // 60} minutos. Se não foi você que pediu, ignore este e-mail "
            f"e avise o time de tecnologia.\n\nSistema de Termos · Empresa")
    except liberacao.ErroLiberacao as e:
        raise ErroAcesso(str(e)) from e
    with _trava:
        _codigos[chave] = {"hash": _hash(codigo), "expira": agora + VALIDADE_SEG, "tentativas": 0, "enviado": agora}
    return liberacao.mascarar(email)


def conferir_codigo(finalidade, email, codigo):
    """Confere o código (uso único). Levanta ErroAcesso se estiver errado, vencido ou esgotado."""
    chave = (finalidade, normalizar(email))
    with _trava:
        dados = _codigos.get(chave)
        if not dados:
            raise ErroAcesso("Peça um novo código.")
        if time.time() > dados["expira"]:
            _codigos.pop(chave, None)
            raise ErroAcesso("O código venceu. Peça um novo.")
        dados["tentativas"] += 1
        if not hmac.compare_digest(dados["hash"], _hash((codigo or "").strip())):
            if dados["tentativas"] >= MAX_TENTATIVAS_CODIGO:
                _codigos.pop(chave, None)
                raise ErroAcesso("Código incorreto. Limite de tentativas atingido: peça um novo código.")
            raise ErroAcesso(f"Código incorreto. Restam {MAX_TENTATIVAS_CODIGO - dados['tentativas']} tentativa(s).")
        _codigos.pop(chave, None)
