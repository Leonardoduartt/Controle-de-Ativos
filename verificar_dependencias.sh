#!/usr/bin/env sh
# Confere as dependências Python:
#   1) requirements.txt corresponde a requirements.in (ninguém editou à mão nem esqueceu de gerar de novo);
#   2) pip-audit: nenhuma vulnerabilidade conhecida (CVE/GHSA/PYSEC) nas versões fixadas;
#   3) instala com --require-hashes num ambiente limpo e roda pip check.
# Roda num container descartável (precisa só do Docker); nada é instalado no servidor. Sai com erro se falhar.
#
#   ./verificar_dependencias.sh            (rodar na pasta do projeto; sugestão: uma vez por mês e antes de publicar)
set -eu
cd "$(dirname "$0")"
# mesma imagem base do Dockerfile
IMAGEM="python:3.12.16-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b"
FERRAMENTAS="uv==0.13.8 pip-audit==2.10.1"

docker run --rm --network bridge \
    -v "$(pwd)/requirements.in:/r/requirements.in:ro" \
    -v "$(pwd)/requirements.txt:/r/requirements.txt:ro" \
    -e FERRAMENTAS="$FERRAMENTAS" \
    "$IMAGEM" sh -euc '
pip install -q --root-user-action=ignore --disable-pip-version-check $FERRAMENTAS >/dev/null
cd /tmp && cp /r/requirements.in /r/requirements.txt .
falhou=0

echo "== 1) requirements.txt x requirements.in"
cp requirements.txt gerado.txt
uv pip compile requirements.in --universal --python-version 3.11 --generate-hashes \
    --annotation-style line --no-header -q -o gerado.txt
grep -E "^[A-Za-z]" requirements.txt | sed "s/ .*//" | sort > atual.lst
grep -E "^[A-Za-z]" gerado.txt       | sed "s/ .*//" | sort > novo.lst
if diff -u atual.lst novo.lst; then echo "OK: em sincronia ($(wc -l < atual.lst) pacotes)"
else echo "ERRO: requirements.txt desatualizado; gere de novo (comando no topo do requirements.in)"; falhou=1; fi

echo "== 2) pip-audit"
if pip-audit -r requirements.txt --require-hashes --disable-pip --progress-spinner off; then :; else falhou=1; fi

echo "== 3) instalação com --require-hashes"
python -m venv /tmp/v
if /tmp/v/bin/pip install -q --disable-pip-version-check --require-hashes -r requirements.txt && /tmp/v/bin/pip check
then echo "OK: instala com hashes conferidos"; else falhou=1; fi

[ "$falhou" = 0 ] && echo "== TUDO OK" || { echo "== HÁ PROBLEMAS (veja acima)"; exit 1; }
'
