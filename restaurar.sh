#!/usr/bin/env bash
# Abre um backup cifrado (backup.sh, instalado no servidor como /usr/local/sbin/termo-ativos-backup) numa pasta
# NOVA ou vazia. Nunca sobrescreve nada.
#
#   ./restaurar.sh <arquivo .tar.gz.age> <chave privada age> <pasta de destino vazia>
#
# Exemplos:
#   # teste de restauração (faça todo mês, de preferência num computador que não seja o servidor):
#   ./restaurar.sh /mnt/backup/termo-ativos/termos_20261113_020000.tar.gz.age ~/chave-backup.txt /tmp/teste-restauracao
#   # restauração real: veja SERVIDOR.md, "Restaurar um backup" (passo a passo para pôr no lugar de saida/)
#
# Confere o checksum (.sha256 ao lado do arquivo) antes de abrir. Os arquivos restaurados ficam com pastas 700 e
# arquivos 600. A chave privada nunca é copiada nem impressa.
set -euo pipefail
umask 077
[ $# -eq 3 ] || { sed -n '2,12p' "$0"; exit 2; }
ARQ="$1" CHAVE="$2" DESTINO="$3"

erro() { echo "ERRO: $*" >&2; exit 1; }
command -v age >/dev/null || erro "falta o age: sudo apt install age"
[ -f "$ARQ" ] || erro "arquivo não encontrado: $ARQ"
[ -f "$CHAVE" ] || erro "chave privada não encontrada: $CHAVE"
if [ -e "$DESTINO" ] && [ -n "$(ls -A "$DESTINO" 2>/dev/null)" ]; then
    erro "$DESTINO já tem arquivos: escolha uma pasta nova ou vazia (este script nunca sobrescreve)."
fi

if [ -f "$ARQ.sha256" ]; then
    (cd "$(dirname "$ARQ")" && sha256sum -c --quiet "$(basename "$ARQ").sha256") \
        || erro "checksum NÃO confere: o arquivo foi alterado ou corrompido. Use outro backup."
    echo "Checksum conferido."
else
    echo "AVISO: sem $ARQ.sha256; não dá para conferir a integridade antes de abrir."
fi

mkdir -p "$DESTINO"
chmod 700 "$DESTINO"
age -d -i "$CHAVE" "$ARQ" | tar -xzf - -C "$DESTINO" --no-same-owner --no-same-permissions
find "$DESTINO" -type d -exec chmod 700 {} +
find "$DESTINO" -type f -exec chmod 600 {} +
echo "Restaurado em $DESTINO: $(find "$DESTINO" -type f | wc -l) arquivo(s)."
ls -la "$DESTINO"
