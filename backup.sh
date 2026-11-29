#!/usr/bin/env bash
# Backup CIFRADO dos termos (saida/) e, em arquivo separado, das chaves (.env e secrets/).
# Agendado pelo cron do root (veja SERVIDOR.md, etapa 9).
#
# Roda INSTALADO em /usr/local/sbin/termo-ativos-backup (dono root, modo 755): o cron do root e a regra
# "sudo sem senha" apontam para lá, e não para /srv/termo-ativos/backup.sh, que o administrador pode editar.
#   sudo install -o root -g root -m 755 /srv/termo-ativos/backup.sh /usr/local/sbin/termo-ativos-backup
# Ao atualizar este arquivo, reinstale com o mesmo comando (o ./atualizar.sh avisa quando a cópia instalada
# está diferente).
#
#   sudo termo-ativos-backup [pasta de destino]     padrão: /srv/backups/termo-ativos
#
# Pasta do projeto: a deste script quando ele roda de dentro dela (sudo ./backup.sh, para testar); instalado,
# TERMO_ATIVOS_PASTA (só pelo cron do root; o sudo descarta a variável) ou /srv/termo-ativos.
#
# Cifra com age (https://age-encryption.org) para a(s) CHAVE(S) PÚBLICA(S) em backup-destinatarios.txt:
# o servidor só consegue CRIAR backups, nunca abri-los. A chave privada fica fora do servidor (cofre de senhas
# da empresa + cópia offline). Nenhum dado pessoal ou chave passa em claro pelo disco: tar | age direto.
#
# Gera, a cada execução:
#   termos_AAAAMMDD_HHMMSS.tar.gz.age    + .sha256   (saida/: termos, usuários, inventário, auditoria)
#   segredos_AAAAMMDD_HHMMSS.tar.gz.age  + .sha256   (.env e secrets/; destinatários próprios, se configurados)
# Retenção: os diários ficam 30 dias; o primeiro de cada mês vira "mensal" e fica 10 anos.
# Restaurar: ./restaurar.sh (veja SERVIDOR.md, "Restaurar um backup").
#
# Variáveis opcionais:
#   BACKUP_DESTINATARIOS           arquivo com as chaves públicas age (padrão: ./backup-destinatarios.txt)
#   BACKUP_DESTINATARIOS_SEGREDOS  idem só para o backup das chaves (padrão: o mesmo arquivo)
#
# IMPORTANTE: o destino deve ficar FORA do disco do servidor (HD externo, NAS), senão uma falha no disco leva
# os termos e o backup juntos.
set -euo pipefail
PASTA_SCRIPT="$(cd "$(dirname "$0")" && pwd)"
if [ -f "$PASTA_SCRIPT/docker-compose.yml" ]; then
    PROJETO="$PASTA_SCRIPT"                              # sudo ./backup.sh na pasta do projeto
else
    PROJETO="${TERMO_ATIVOS_PASTA:-/srv/termo-ativos}"   # instalado em /usr/local/sbin
fi
cd "$PROJETO" || { echo "ERRO: pasta do projeto $PROJETO não encontrada (TERMO_ATIVOS_PASTA)." >&2; exit 1; }
umask 077
DESTINO="${1:-/srv/backups/termo-ativos}"
DESTINATARIOS="${BACKUP_DESTINATARIOS:-$(pwd)/backup-destinatarios.txt}"
DESTINATARIOS_SEGREDOS="${BACKUP_DESTINATARIOS_SEGREDOS:-$DESTINATARIOS}"
DIAS_DIARIO=30
DIAS_MENSAL=3660   # 10 anos (com folga para os anos bissextos)

erro() { echo "ERRO: $*" >&2; exit 1; }
[ "$(id -u)" = 0 ] || erro "rode como root (sudo termo-ativos-backup): saida/ e secrets/ são do usuário do app, com permissão 600."
command -v age >/dev/null || erro "falta o age: sudo apt install age"
for f in "$DESTINATARIOS" "$DESTINATARIOS_SEGREDOS"; do
    [ -s "$f" ] || erro "falta a lista de chaves públicas do backup ($f). Veja SERVIDOR.md, etapa 9.1. Sem ela o backup NÃO é feito em claro."
    grep -Eq '^(age1|ssh-)' "$f" || erro "$f não tem nenhuma chave pública age (age1...)."
done
[ -d saida ] || erro "não há saida/ em $(pwd)."
# cópia instalada diferente da versão do projeto: avisa (o backup continua; reinstale para valer a nova versão)
if [ "$PASTA_SCRIPT/$(basename "$0")" != "$PROJETO/backup.sh" ] && [ -f backup.sh ] && ! cmp -s "$0" backup.sh; then
    echo "AVISO: $0 está diferente de $PROJETO/backup.sh. Confira e reinstale (SERVIDOR.md, etapa 9.2):" >&2
    echo "       sudo install -o root -g root -m 755 $PROJETO/backup.sh /usr/local/sbin/termo-ativos-backup" >&2
fi

mkdir -p "$DESTINO"
chmod 700 "$DESTINO"
QUANDO="$(date +%Y%m%d_%H%M%S)"

# cifra direto do tar (nada em claro no disco), confere que o tar.gz é legível enquanto passa e grava o checksum
cifrar() {  # cifrar <nome> <arquivo de destinatários> <itens...>
    local nome="$1" dest="$2"; shift 2
    local arq="$DESTINO/${nome}_${QUANDO}.tar.gz.age" contagem
    contagem="$(mktemp)"
    tar -czf - "$@" | tee >(tar -tzf - | wc -l > "$contagem") | age -R "$dest" -o "$arq.tmp"
    wait
    [ "$(head -c 21 "$arq.tmp")" = "age-encryption.org/v1" ] || erro "$arq não ficou no formato age"
    mv "$arq.tmp" "$arq"
    chmod 600 "$arq"
    (cd "$DESTINO" && sha256sum "$(basename "$arq")" > "$(basename "$arq").sha256" && sha256sum -c --quiet "$(basename "$arq").sha256")
    chmod 600 "$arq.sha256"
    local n; n="$(cat "$contagem")"; rm -f "$contagem"
    [ "$n" -gt 0 ] || erro "$arq ficou vazio"
    echo "Backup ok: $arq ($(du -h "$arq" | cut -f1), $n item(ns), checksum conferido)"
    ULTIMO="$arq"
}

cifrar termos "$DESTINATARIOS" saida
TERMOS="$ULTIMO"
segredos=()
[ -f .env ] && segredos+=(.env)
[ -d secrets ] && segredos+=(secrets)
if [ "${#segredos[@]}" -gt 0 ]; then
    cifrar segredos "$DESTINATARIOS_SEGREDOS" "${segredos[@]}"
    SEGREDOS="$ULTIMO"
else
    SEGREDOS=""
fi

# primeiro backup do mês (normalmente o do dia 1º) vira mensal
MES="$(date +%Y%m)"
for par in "termos:$TERMOS" "segredos:$SEGREDOS"; do
    nome="${par%%:*}" arq="${par#*:}"
    [ -n "$arq" ] || continue
    mensal="$DESTINO/${nome}_mensal_${MES}.tar.gz.age"
    if [ ! -f "$mensal" ]; then
        cp -p "$arq" "$mensal"
        (cd "$DESTINO" && sha256sum "$(basename "$mensal")" > "$(basename "$mensal").sha256")
        chmod 600 "$mensal.sha256"
        echo "Backup mensal: $mensal"
    fi
done

find "$DESTINO" \( -name 'termos_2*.tar.gz.age*' -o -name 'segredos_2*.tar.gz.age*' \) -mtime +"$DIAS_DIARIO" -delete
find "$DESTINO" \( -name 'termos_mensal_*.tar.gz.age*' -o -name 'segredos_mensal_*.tar.gz.age*' \) -mtime +"$DIAS_MENSAL" -delete

# backups antigos, de antes da criptografia (termos_*.tar.gz em claro, com o .env dentro): os diários seguem a
# retenção de 30 dias de sempre; os mensais NÃO são apagados por este script. Decida o que fazer com eles.
find "$DESTINO" -name 'termos_2*.tar.gz' -mtime +"$DIAS_DIARIO" -delete
antigos="$(find "$DESTINO" -name 'termos_*.tar.gz' | wc -l)"
if [ "$antigos" -gt 0 ]; then
    echo "AVISO: $antigos backup(s) antigo(s) SEM criptografia em $DESTINO (termos_*.tar.gz, com o .env dentro)."
    echo "       Veja SERVIDOR.md, etapa 9.3: cifre-os ou apague-os conforme a política de retenção."
fi
