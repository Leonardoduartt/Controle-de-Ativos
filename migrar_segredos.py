#!/usr/bin/env python3
"""Move as chaves do .env para secrets/ (Docker secrets), no servidor Linux. Uma vez, depois de atualizar o código.

    sudo python3 migrar_segredos.py --dry-run     # só mostra o que faria (nada é gravado)
    sudo python3 migrar_segredos.py               # pede confirmação e migra
    sudo python3 migrar_segredos.py --sim         # migra sem perguntar
(sudo: secrets/ é do usuário do app; o .env continua com o dono de antes. Depois, ./atualizar.sh acerta os donos.)

O que faz (pode rodar quantas vezes quiser: o que já foi migrado não muda):
  - cria secrets/ (700) e um arquivo por segredo (600), vazio se a chave não é usada;
  - para cada chave preenchida no .env: grava em secrets/<nome> e comenta a linha no .env;
  - SECRET_KEY sem valor: reaproveita saida/acesso/chave_sessao (ninguém perde a sessão) ou gera uma nova;
  - antes de mudar o .env, guarda uma cópia em .env.bak-AAAAMMDDHHMMSS (600). Apague-a depois de conferir.
Nunca mostra valores: só nomes e tamanhos. Não apaga nada de saida/.
"""
import argparse
import os
import re
import secrets
import sys
from datetime import datetime

# Variável do .env -> arquivo em secrets/ (mesmos nomes do docker-compose.yml)
SEGREDOS = ("SECRET_KEY", "GRAPH_CLIENT_SECRET", "GROQ_API_KEY", "D4SIGN_TOKEN_API", "D4SIGN_CRYPT_KEY",
            "D4SIGN_HMAC_SECRET", "D4SIGN_WEBHOOK_SEGREDO")
RE_LINHA = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")
TAMANHO_MIN_SECRET_KEY = 32


def arquivo_de(nome):
    return nome.lower()


def ler(caminho):
    try:
        with open(caminho, encoding="utf-8-sig") as f:
            return f.read()
    except FileNotFoundError:
        return None


def gravar_600(caminho, texto, simular, dono=None):
    """Grava com permissão 600. dono=(uid, gid): mantém o dono original (o .env é do administrador, não do root,
    mesmo quando o script roda com sudo; os arquivos de secrets/ o atualizar.sh passa para o usuário do app)."""
    if simular:
        return
    tmp = caminho + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(texto)
    os.replace(tmp, caminho)
    if os.name != "nt":
        os.chmod(caminho, 0o600)
        if dono and hasattr(os, "geteuid") and os.geteuid() == 0:
            os.chown(caminho, *dono)


def planejar(pasta):
    """Devolve (acoes, problemas, novas_linhas_env). Cada ação: (descrição, função que executa)."""
    acoes, problemas = [], []
    pasta_sec = os.path.join(pasta, "secrets")
    env_caminho = os.path.join(pasta, ".env")
    texto_env = ler(env_caminho)
    linhas = texto_env.splitlines() if texto_env is not None else []
    if texto_env is None:
        problemas.append(".env não encontrado: só os arquivos de secrets/ serão preparados.")

    if not os.path.isdir(pasta_sec):
        acoes.append(("criar secrets/ (700)", lambda s: s or os.makedirs(pasta_sec, mode=0o700, exist_ok=True)))
    elif os.name != "nt" and os.stat(pasta_sec).st_mode & 0o077:
        acoes.append(("corrigir permissão de secrets/ para 700", lambda s: s or os.chmod(pasta_sec, 0o700)))

    hoje = datetime.now().strftime("%Y-%m-%d")
    mudou_env = False
    for nome in SEGREDOS:
        destino = os.path.join(pasta_sec, arquivo_de(nome))
        atual = (ler(destino) or "").strip()
        idx, valor = None, ""
        for i, linha in enumerate(linhas):
            m = RE_LINHA.match(linha)
            if m and m.group(1) == nome:
                idx, valor = i, m.group(2).strip('"').strip("'")
        rel = f"secrets/{arquivo_de(nome)}"

        if valor.startswith("dpapi:"):
            problemas.append(f"{nome} está criptografado com DPAPI (Windows) e não abre aqui. Digite a chave em claro "
                             f"em {rel} (nano {rel}; chmod 600 {rel}) e apague a linha {nome}= do .env.")
            continue
        if valor and atual and valor != atual:
            problemas.append(f"{nome}: o .env e {rel} têm valores DIFERENTES. Decida qual vale, deixe-o em {rel} "
                             f"e apague a linha {nome}= do .env. Nada foi alterado para {nome}.")
            continue
        if valor and not atual:
            acoes.append((f"{nome} ({len(valor)} caracteres): .env -> {rel} (600)",
                          lambda s, d=destino, v=valor: gravar_600(d, v + "\n", s)))
        if valor:
            linhas[idx] = f"# {nome}= (movido para {rel} em {hoje}; o valor não fica mais no .env)"
            mudou_env = True
            acoes.append((f"{nome}: comentar a linha no .env", lambda s: None))
            continue
        if atual:
            if os.name != "nt" and os.stat(destino).st_mode & 0o077:
                acoes.append((f"corrigir permissão de {rel} para 600", lambda s, d=destino: s or os.chmod(d, 0o600)))
            continue
        # sem valor em lugar nenhum
        if nome == "SECRET_KEY":
            antiga = (ler(os.path.join(pasta, "saida", "acesso", "chave_sessao")) or "").strip()
            if len(antiga) >= TAMANHO_MIN_SECRET_KEY:
                acoes.append((f"SECRET_KEY: copiar saida/acesso/chave_sessao -> {rel} (as sessões abertas continuam)",
                              lambda s, d=destino, v=antiga: gravar_600(d, v + "\n", s)))
            else:
                acoes.append((f"SECRET_KEY: gerar uma nova em {rel} (quem estiver logado entra de novo)",
                              lambda s, d=destino: gravar_600(d, secrets.token_urlsafe(48) + "\n", s)))
        elif not os.path.exists(destino):
            acoes.append((f"{nome}: criar {rel} vazio (600), chave não usada", lambda s, d=destino: gravar_600(d, "", s)))

    if mudou_env:
        bak = env_caminho + ".bak-" + datetime.now().strftime("%Y%m%d%H%M%S")
        novo = "\n".join(linhas) + "\n"
        st = os.stat(env_caminho)
        dono = (st.st_uid, st.st_gid)
        acoes.insert(0, (f"copiar .env -> {os.path.basename(bak)} (600) antes de mudar",
                         lambda s: gravar_600(bak, texto_env, s, dono)))
        acoes.append(("gravar o .env sem as chaves (mesmo dono de antes)",
                      lambda s: gravar_600(env_caminho, novo, s, dono)))
    return acoes, problemas


def main():
    p = argparse.ArgumentParser(description="Move as chaves do .env para secrets/ (sem mostrar valores).")
    p.add_argument("--dry-run", action="store_true", help="só mostra o que faria")
    p.add_argument("--sim", action="store_true", help="não pede confirmação")
    p.add_argument("--pasta", default=os.path.dirname(os.path.abspath(__file__)), help="pasta do projeto")
    a = p.parse_args()
    os.umask(0o077)

    acoes, problemas = planejar(a.pasta)
    for pr in problemas:
        print("ATENÇÃO: " + pr)
    if not acoes:
        print("Nada a fazer: os segredos já estão em secrets/.")
        return 1 if problemas else 0
    print(("Faria" if a.dry_run else "Vai fazer") + ":")
    for desc, _ in acoes:
        print("  - " + desc)
    if a.dry_run:
        print("(--dry-run: nada foi gravado)")
        return 0
    if not a.sim:
        if not sys.stdin.isatty():
            sys.exit("Sem terminal para confirmar: rode de novo com --sim (ou --dry-run para só ver).")
        if input("Confirma? Digite 'sim': ").strip().lower() != "sim":
            sys.exit("Cancelado; nada foi alterado.")
    for desc, fazer in acoes:
        fazer(False)
    print("Pronto. Confira o site (./atualizar.sh) e depois apague a cópia .env.bak-* se ela foi criada.")
    return 1 if problemas else 0


if __name__ == "__main__":
    sys.exit(main())
