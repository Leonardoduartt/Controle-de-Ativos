#!/usr/bin/env python3
"""Procura chaves em claro e arquivos proibidos no repositório. Sem dependências (roda até sem a .venv).

    python procurar_segredos.py            # arquivos versionados + novos não ignorados
    python procurar_segredos.py --staged   # só o que está no índice (usado pelo pre-commit)
    python procurar_segredos.py --pasta X  # uma pasta qualquer (sem git), ex.: um pacote extraído

Sai com código 1 se achar algo. Mostra arquivo, linha e regra, NUNCA o valor (só os 4 primeiros caracteres).
Linha com o marcador "segredo-falso" é ignorada (valores inventados de propósito em testes).
Complementa o gitleaks (.gitleaks.toml): este pega também o que é específico do projeto (.env, secrets/,
chave_sessao, usuarios.json, backups .age, valores dpapi:, chave privada do age).
"""
import argparse
import os
import re
import shutil
import subprocess
import sys

SENSIVEIS = ("SECRET_KEY", "GRAPH_CLIENT_SECRET", "GROQ_API_KEY", "D4SIGN_TOKEN_API", "D4SIGN_CRYPT_KEY",
             "D4SIGN_HMAC_SECRET", "D4SIGN_WEBHOOK_SEGREDO")
REGRAS = [
    ("chave da Groq", re.compile(r"\bgsk_[A-Za-z0-9]{20,}")),
    ("chave estilo OpenAI", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}")),
    ("chave AWS", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("chave privada (PEM)", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("chave privada do age (backup)", re.compile(r"AGE-SECRET-KEY-1[0-9A-Z]{40,}")),
    ("segredo de aplicativo do Entra ID", re.compile(r"(?<![A-Za-z0-9_~.-])[A-Za-z0-9_~.-]{3}8Q~[A-Za-z0-9_~.-]{31,34}")),
    ("token JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("valor dpapi: (chave do .env)", re.compile(r"dpapi:[A-Za-z0-9+/=]{40,}")),
    ("chave do .env com valor", re.compile(r"(?m)^\s*(?:export\s+)?(?:" + "|".join(SENSIVEIS) + r")\s*=\s*['\"]?[^\s'\"#]{8,}")),
    ("tokenAPI/cryptKey na URL", re.compile(r"(?i)\b(?:tokenAPI|cryptKey)=[A-Za-z0-9_-]{16,}")),
]
# arquivos que nunca podem estar no repositório, qualquer que seja o conteúdo
PROIBIDOS = [
    ("arquivo .env", re.compile(r"(^|/)\.env(\.(?!example$)[^/]+)?$")),
    ("chave em secrets/", re.compile(r"(^|/)secrets/.+")),
    ("chave de sessão", re.compile(r"(^|/)chave_sessao$")),
    ("usuários e senhas do login", re.compile(r"(^|/)usuarios\.json$")),
    ("dados de saida/", re.compile(r"^saida/(?!\.gitkeep$).+|^saida[.-][^/]*/")),
    ("backup cifrado", re.compile(r"\.age$")),
]
BINARIOS = (".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf", ".docx", ".xlsx", ".woff", ".woff2", ".ttf",
            ".zip", ".gz", ".pyc")
IGNORAR_PASTAS = {".git", ".venv", "__pycache__", "node_modules"}
MARCADOR = "segredo-falso"


def _executavel_git():
    for c in (shutil.which("git"), r"C:\Program Files\Git\cmd\git.exe"):
        if c and os.path.exists(c):
            return c
    raise OSError("git não encontrado")


def _git(*args, raiz):
    return subprocess.run([_executavel_git(), *args], cwd=raiz, capture_output=True, check=True).stdout


def arquivos(raiz, staged=False, sem_git=False):
    """Devolve [(caminho relativo com /, função que lê os bytes)]."""
    if not sem_git:
        try:
            if staged:
                nomes = _git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z", raiz=raiz)
                return [(n, lambda n=n: _git("show", f":{n}", raiz=raiz))
                        for n in nomes.decode().split("\0") if n]
            nomes = _git("ls-files", "-co", "--exclude-standard", "-z", raiz=raiz)
            return [(n, lambda n=n: open(os.path.join(raiz, n), "rb").read())
                    for n in nomes.decode().split("\0") if n and os.path.isfile(os.path.join(raiz, n))]
        except (OSError, subprocess.CalledProcessError):
            if os.path.isdir(os.path.join(raiz, ".git")):
                # repositório sem git utilizável: percorrer a pasta pegaria .env e saida/ (fora do git) e daria
                # um falso alarme; melhor falhar claro
                raise SystemExit("procurar_segredos: instale o git (ou rode com --pasta numa cópia sem dados).")
            # sem git e sem .git (ex.: pacote extraído): percorre a pasta
    achados = []
    for pasta, subpastas, nomes in os.walk(raiz):
        subpastas[:] = [s for s in subpastas if s not in IGNORAR_PASTAS]
        for n in nomes:
            caminho = os.path.join(pasta, n)
            rel = os.path.relpath(caminho, raiz).replace(os.sep, "/")
            achados.append((rel, lambda c=caminho: open(c, "rb").read()))
    return achados


def procurar(raiz, staged=False, sem_git=False):
    problemas = []
    for rel, ler in arquivos(raiz, staged, sem_git):
        for regra, padrao in PROIBIDOS:
            if padrao.search(rel):
                problemas.append((rel, 0, regra, ""))
        if rel.lower().endswith(BINARIOS):
            continue
        try:
            texto = ler().decode("utf-8", errors="ignore")
        except OSError:
            continue
        for i, linha in enumerate(texto.splitlines(), 1):
            if MARCADOR in linha:
                continue
            for regra, padrao in REGRAS:
                m = padrao.search(linha)
                if m:
                    problemas.append((rel, i, regra, m.group(0)[:4] + "…"))
    return problemas


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--staged", action="store_true")
    p.add_argument("--pasta")
    a = p.parse_args()
    raiz = os.path.abspath(a.pasta or os.path.dirname(os.path.abspath(__file__)))
    problemas = procurar(raiz, staged=a.staged, sem_git=bool(a.pasta))
    for rel, linha, regra, inicio in problemas:
        print(f"SEGREDO? {rel}{':' + str(linha) if linha else ''}  [{regra}]{'  começa com ' + inicio if inicio else ''}")
    if problemas:
        print(f"\n{len(problemas)} problema(s). Tire o valor do arquivo (chaves vão em secrets/ ou no .env, "
              "nunca no git). Valor inventado de propósito num teste: ponha 'segredo-falso' na linha.")
        return 1
    print("Nenhuma chave em claro nem arquivo proibido.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
