"""Proteção das chaves do .env: nenhum valor sensível aparece em tela, API, auditoria, registros, log ou console.

Funciona pelo VALOR: se uma mensagem de erro de um serviço externo (Microsoft, D4Sign, Groq) devolver
uma chave, o texto é trocado por OCULTO antes de sair do servidor ou de ser gravado.
"""
import base64
import logging
import os
import re
import sys

OCULTO = "[chave oculta]"
PREFIXO = "dpapi:"  # valor criptografado no .env (python segredos.py proteger)
_ENTROPIA = b"termo-ativos/.env"

# Variáveis do .env cujo valor nunca pode aparecer (identificadores do Azure entram por precaução)
SENSIVEIS = ("SECRET_KEY", "GRAPH_CLIENT_SECRET", "GRAPH_CLIENT_ID", "GRAPH_TENANT_ID", "GROQ_API_KEY",
             "D4SIGN_TOKEN_API", "D4SIGN_CRYPT_KEY", "D4SIGN_HMAC_SECRET", "D4SIGN_WEBHOOK_SEGREDO",
             "D4SIGN_SAFE_UUID", "D4SIGN_FOLDER_UUID")
TAMANHO_MINIMO = 8  # valores curtos ("1", "true") não são chave e trocariam texto comum

# Formatos de chave mesmo quando o valor não veio do .env (ex.: token de acesso devolvido num erro)
PADROES = [
    (re.compile(r"(?i)\b(tokenAPI|cryptKey|client_secret|access_token|refresh_token|api[_-]?key)=([^&\s\"']+)"),
     lambda m: f"{m.group(1)}={OCULTO}"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}"), lambda m: f"Bearer {OCULTO}"),
    (re.compile(r"\bgsk_[A-Za-z0-9]{16,}"), lambda m: OCULTO),  # formato das chaves da Groq
]

_extras = set()


def registrar(valor):
    """Inclui um segredo que não está no .env (ex.: a chave de sessão gerada em saida/acesso)."""
    if isinstance(valor, bytes):
        valor = valor.decode(errors="ignore")
    if isinstance(valor, str) and len(valor.strip()) >= TAMANHO_MINIMO:
        _extras.add(valor.strip())


def _valores():
    vals = {(os.environ.get(k) or "").strip() for k in SENSIVEIS} | _extras
    return sorted((v for v in vals if len(v) >= TAMANHO_MINIMO), key=len, reverse=True)


def mascarar(texto):
    if not isinstance(texto, str) or not texto:
        return texto
    for v in _valores():
        if v in texto:
            texto = texto.replace(v, OCULTO)
    for padrao, troca in PADROES:
        texto = padrao.sub(troca, texto)
    return texto


def mascarar_obj(obj):
    """Mesma proteção para dicionários/listas que vão virar JSON."""
    if isinstance(obj, str):
        return mascarar(obj)
    if isinstance(obj, dict):
        return {k: mascarar_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [mascarar_obj(v) for v in obj]
    if isinstance(obj, tuple):
        return tuple(mascarar_obj(v) for v in obj)
    return obj


# ---------------------------------------------------------------- log e console
class _Saida:
    """Envolve stdout/stderr: o que for impresso passa pelo mascarar()."""

    def __init__(self, original):
        self._original = original

    def write(self, s):
        return self._original.write(mascarar(s) if isinstance(s, str) else s)

    def __getattr__(self, nome):
        return getattr(self._original, nome)


_instalado = False


def instalar():
    """Liga a proteção em todo log (inclusive tracebacks) e no console. Pode ser chamada mais de uma vez."""
    global _instalado
    if _instalado:
        return
    _instalado = True
    fabrica_original = logging.getLogRecordFactory()

    def fabrica(*args, **kwargs):
        r = fabrica_original(*args, **kwargs)
        try:
            r.msg, r.args = mascarar(r.getMessage()), ()
            if r.exc_info:
                r.exc_text = mascarar(logging.Formatter().formatException(r.exc_info))
        except Exception:
            pass
        return r

    logging.setLogRecordFactory(fabrica)
    for nome in ("stdout", "stderr"):
        atual = getattr(sys, nome, None)
        if atual is not None and not isinstance(atual, _Saida):
            setattr(sys, nome, _Saida(atual))


# ---------------------------------------------------------------- criptografia do .env (Windows DPAPI)
# O valor fica como CHAVE=dpapi:<base64>. Só o MESMO usuário do Windows, no MESMO computador, consegue abrir:
# o arquivo no OneDrive, numa cópia ou num zip não revela a chave.
def _dpapi(dados, proteger):
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def blob(b):
        buf = ctypes.create_string_buffer(b, len(b))
        return Blob(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    entrada, _b1 = blob(dados)
    entropia, _b2 = blob(_ENTROPIA)
    saida = Blob()
    crypt32 = ctypes.windll.crypt32
    funcao = crypt32.CryptProtectData if proteger else crypt32.CryptUnprotectData
    if not funcao(ctypes.byref(entrada), None, ctypes.byref(entropia), None, None, 0x1, ctypes.byref(saida)):
        raise OSError("DPAPI recusou a operação (o .env foi criptografado por outro usuário ou computador?)")
    try:
        return ctypes.string_at(saida.pbData, saida.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(saida.pbData)


def proteger_valor(texto):
    return PREFIXO + base64.b64encode(_dpapi(texto.encode("utf-8"), True)).decode("ascii")


class ErroSegredo(Exception):
    """Configuração de segredo inválida. A mensagem cita só o NOME da variável, nunca o valor."""


class ErroDpapiForaDoWindows(ErroSegredo, OSError):
    pass


def abrir_valor(valor, nome=""):
    """Valor do .env já pronto para uso.

    - texto puro passa direto (servidor Linux: o valor vem de secrets/ via NOME_FILE ou do ambiente);
    - dpapi:... é aberto, mas só no Windows onde foi criptografado;
    - no Linux, dpapi:... é ERRO explícito (antes virava valor vazio sem ninguém perceber).
    """
    if not valor.startswith(PREFIXO):
        return valor
    if os.name != "nt":
        raise ErroDpapiForaDoWindows(
            f"{nome or 'Valor'} está criptografado com DPAPI (dpapi:...), que só abre no Windows onde foi "
            "criptografado. No servidor Linux, grave a chave em claro num arquivo de secrets/ (permissão 600) "
            f"e aponte {nome + '_FILE' if nome else 'NOME_FILE'} para ele. Veja SERVIDOR.md.")
    return _dpapi(base64.b64decode(valor[len(PREFIXO):]), False).decode("utf-8")


# ---------------------------------------------------------------- segredos em arquivo (Docker secrets / Linux)
# Convenção NOME_FILE: GROQ_API_KEY_FILE=/run/secrets/groq_api_key faz GROQ_API_KEY valer o conteúdo do arquivo.
def ler_arquivo_segredo(caminho, nome):
    try:
        with open(caminho, encoding="utf-8-sig") as f:
            return f.read().strip()
    except OSError as e:
        raise ErroSegredo(f"{nome}_FILE aponta para um arquivo que não pôde ser lido "
                          f"({e.__class__.__name__}: {e.strerror or 'erro'}).") from None


def carregar_segredos_ambiente(nomes=SENSIVEIS):
    """Resolve NOME_FILE e dpapi: das variáveis sensíveis já no ambiente e registra os valores para mascarar.

    Devolve (erros, avisos): listas de mensagens que citam só nomes de variáveis.
    Regras:
      - NOME_FILE com arquivo não vazio e NOME também preenchido: erro (duas fontes, qual vale?);
      - NOME_FILE com arquivo vazio: vale NOME do ambiente/.env (migração gradual), com aviso se houver valor;
      - valor dpapi: no Linux: erro explicativo; no Windows com usuário/computador errado: aviso e valor vazio.
    """
    erros, avisos = [], []
    for nome in nomes:
        direto = (os.environ.get(nome) or "").strip()
        arquivo = (os.environ.get(nome + "_FILE") or "").strip()
        if arquivo:
            try:
                do_arquivo = ler_arquivo_segredo(arquivo, nome)
            except ErroSegredo as e:
                erros.append(str(e))
                continue
            if do_arquivo and direto:
                erros.append(f"{nome} está definido duas vezes (no ambiente/.env e em {nome}_FILE). "
                             f"Apague a linha {nome}= do .env e deixe só o arquivo de secrets/.")
                continue
            if do_arquivo:
                direto = do_arquivo
            elif direto:
                avisos.append(f"{nome}_FILE aponta para um arquivo vazio; usando {nome} do .env. "
                              "Mova o valor para secrets/ (veja SERVIDOR.md).")
        if direto.startswith(PREFIXO):
            try:
                direto = abrir_valor(direto, nome)
            except ErroDpapiForaDoWindows as e:
                erros.append(str(e))
                continue
            except Exception:
                avisos.append(f"{nome} está criptografada para outro usuário/computador: digite a chave de novo "
                              "no .env e rode 'python segredos.py proteger'")
                direto = ""
        if direto or nome in os.environ:
            os.environ[nome] = direto
        registrar(direto)
    return erros, avisos


def proteger_arquivo(caminho):
    """Criptografa no lugar os valores sensíveis do .env. Confere tudo antes de gravar; nunca imprime valores."""
    with open(caminho, encoding="utf-8-sig") as f:
        linhas = f.read().splitlines()
    novas, feitas = [], []
    for linha in linhas:
        m = re.match(r"^(\s*)([A-Za-z_][A-Za-z0-9_]*)(\s*=\s*)(.*)$", linha)
        if m and m.group(2) in SENSIVEIS:
            valor = m.group(4).strip().strip('"').strip("'")
            if valor and not valor.startswith(PREFIXO):
                cifrado = proteger_valor(valor)
                if abrir_valor(cifrado) != valor:
                    raise OSError(f"Conferência falhou em {m.group(2)}; nada foi alterado.")
                linha = f"{m.group(1)}{m.group(2)}{m.group(3)}{cifrado}"
                feitas.append(m.group(2))
        novas.append(linha)
    if feitas:
        tmp = caminho + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(novas) + "\n")
        os.replace(tmp, caminho)
    return feitas


if __name__ == "__main__":
    # Uso (na pasta do projeto):  .venv\Scripts\python.exe segredos.py proteger
    if sys.argv[1:2] != ["proteger"]:
        sys.exit("Uso: python segredos.py proteger")
    alvo = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    feitas = proteger_arquivo(alvo)
    print("Criptografadas: " + (", ".join(feitas) if feitas else "nenhuma (já estavam protegidas ou vazias)"))
