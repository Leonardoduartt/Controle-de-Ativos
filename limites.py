"""Limite de requisições por IP (janela deslizante, em memória) nas rotas de login, senha e assistente de IA.

Complementa o bloqueio por e-mail de acesso.py: aquele protege UMA conta; este impede que um mesmo computador
teste muitas senhas, códigos ou e-mails, ou gaste a cota da IA. Fica na memória do processo (uma instância só,
como o resto do sistema): reiniciar o app zera os contadores.

O IP vem de request.remote_addr, que o Waitress só troca pelo do X-Forwarded-For quando a conexão vem do
proxy confiável (TRUSTED_PROXY, o Caddy). Ninguém de fora escolhe o próprio IP mandando o cabeçalho.
"""
import threading
import time
from collections import deque

# grupo -> (máximo de requisições, janela em segundos)
REGRAS = {
    "login": (20, 10 * 60),        # senha + código + reenvio: ~4 logins completos com erros por 10 min
    "senha": (10, 15 * 60),        # "esqueci minha senha": dispara e-mail
    "senha_link": (20, 15 * 60),   # link do convite/redefinição
    "assistente": (40, 5 * 60),    # IA (além da cota por usuário de assistente.py)
}

# endpoint do Flask -> grupo. Só os métodos listados contam.
ROTAS = {
    "login": ("login", {"POST"}),
    "login_codigo": ("login", {"POST"}),
    "login_reenviar": ("login", {"POST"}),
    "senha_esqueci": ("senha", {"POST"}),
    "senha_nova": ("senha", {"POST"}),
    "senha_reenviar": ("senha", {"POST"}),
    "senha_link": ("senha_link", {"GET", "POST"}),
    "perguntar_assistente": ("assistente", {"POST"}),
}

_MAX_CHAVES = 50_000  # teto de memória: IPs diferentes demais (ataque distribuído) não estouram o processo
_eventos = {}          # (grupo, ip) -> deque de instantes
_trava = threading.Lock()


def zerar():
    with _trava:
        _eventos.clear()
        _recusas.clear()


def _limpar_velhos(agora):
    for chave in list(_eventos):
        _, janela = REGRAS[chave[0]]
        fila = _eventos[chave]
        while fila and fila[0] <= agora - janela:
            fila.popleft()
        if not fila:
            del _eventos[chave]


def registrar(grupo, ip, agora=None):
    """Conta uma requisição. Devolve 0 se pode seguir, ou os segundos até liberar (para o Retry-After)."""
    maximo, janela = REGRAS[grupo]
    agora = time.monotonic() if agora is None else agora
    chave = (grupo, ip or "?")
    with _trava:
        if len(_eventos) >= _MAX_CHAVES:
            _limpar_velhos(agora)
        fila = _eventos.setdefault(chave, deque())
        while fila and fila[0] <= agora - janela:
            fila.popleft()
        if len(fila) >= maximo:
            return max(1, int(fila[0] + janela - agora) + 1)
        fila.append(agora)
        return 0


_recusas = {}  # (grupo, ip) -> instante da última recusa registrada na auditoria


def primeira_recusa(grupo, ip, agora=None):
    """True na primeira recusa de (grupo, ip) dentro da janela: a auditoria registra uma vez, não a cada tentativa."""
    _, janela = REGRAS[grupo]
    agora = time.monotonic() if agora is None else agora
    chave = (grupo, ip or "?")
    with _trava:
        if len(_recusas) >= _MAX_CHAVES:
            _recusas.clear()
        if agora - _recusas.get(chave, -janela - 1) <= janela:
            return False
        _recusas[chave] = agora
        return True


def grupo_da_rota(endpoint, metodo):
    regra = ROTAS.get(endpoint or "")
    return regra[0] if regra and metodo in regra[1] else None
