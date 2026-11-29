#!/usr/bin/env sh
# Publica a versão atual do código no servidor (rodar na pasta do projeto, no servidor).
# Os termos em saida/, o .env e as chaves em secrets/ não são alterados: só o dono e as permissões são conferidos.
#
# O app roda com o usuário de sistema APP_USUARIO (padrão "termo-ativos", sem shell), dono de saida/ e secrets/
# (pastas 700, arquivos 600). Criar uma vez (SERVIDOR.md, etapa 5.1):
#   sudo useradd --system --no-create-home --shell /usr/sbin/nologin termo-ativos
set -e
cd "$(dirname "$0")"
umask 077
[ -f .env ] || { echo "Falta o arquivo .env (copie de .env.example e preencha)."; exit 1; }
[ -d .git ] && git pull --ff-only

# ---- usuário que roda o app
APP_USUARIO="${APP_USUARIO:-termo-ativos}"
if id -u "$APP_USUARIO" >/dev/null 2>&1; then
    APP_UID="$(id -u "$APP_USUARIO")" APP_GID="$(id -g "$APP_USUARIO")"
else
    echo "AVISO: o usuário dedicado '$APP_USUARIO' não existe; o app vai rodar com o seu usuário ($(id -un))."
    echo "       Crie-o (sudo useradd --system --no-create-home --shell /usr/sbin/nologin $APP_USUARIO) e rode de novo."
    APP_UID="$(id -u)" APP_GID="$(id -g)"
fi
export APP_UID APP_GID
# grava no .env para que "docker compose up/restart" direto também use o mesmo usuário
for v in APP_UID APP_GID; do
    eval "valor=\$$v"
    if grep -q "^$v=" .env; then sed -i "s/^$v=.*/$v=$valor/" .env; else printf '%s=%s\n' "$v" "$valor" >> .env; fi
done
chmod 600 .env   # o .env fica com você (o docker compose o lê no servidor); não vai para dentro do container

docker compose build

# ---- dono e permissões de saida/ e secrets/ (feito como root num container descartável: os arquivos são
# do usuário do app e o seu usuário não os lê). Cria os arquivos de chave que faltarem, vazios.
SEGREDOS="secret_key graph_client_secret groq_api_key d4sign_token_api d4sign_crypt_key d4sign_hmac_secret d4sign_webhook_segredo"
mkdir -p saida
docker run --rm --user 0 --network none --entrypoint sh \
    -v "$(pwd)/saida:/d/saida" -v "$(pwd)/secrets:/d/secrets" \
    -e U="$APP_UID" -e G="$APP_GID" -e SEGREDOS="$SEGREDOS" termo-ativos:latest -c '
set -e
cd /d
for s in $SEGREDOS; do
    [ -f "secrets/$s" ] || { : > "secrets/$s"; echo "== secrets/$s criado vazio (chave não usada)"; }
done
if [ ! -s secrets/secret_key ]; then
    echo "ERRO: falta a SECRET_KEY em secrets/secret_key. Rode uma vez:"
    echo "    sudo python3 migrar_segredos.py --dry-run    # confere"
    echo "    sudo python3 migrar_segredos.py              # move as chaves do .env para secrets/"
    exit 3
fi
errados=$(find saida secrets \( ! -user "$U" -o ! -group "$G" \) -o \( -type d ! -perm 700 \) \
          -o \( -type f ! -perm 600 \) | wc -l)
chown -R "$U:$G" saida secrets
find saida secrets -type d -exec chmod 700 {} +
find saida secrets -type f -exec chmod 600 {} +
echo "== Permissões: saida/ e secrets/ com dono $U:$G, pastas 700, arquivos 600 ($errados item(ns) corrigido(s))"
'

docker compose up -d
docker image prune -f >/dev/null

# ---- backup instalado (SERVIDOR.md, etapa 9.2): o cron do root e o "sudo sem senha" rodam a cópia em
# /usr/local/sbin (dono root, 755), que este usuário não edita. Só o root reinstala; os demais recebem o aviso.
BACKUP_INSTALADO=/usr/local/sbin/termo-ativos-backup
if [ "$(id -u)" = 0 ]; then
    install -o root -g root -m 755 backup.sh "$BACKUP_INSTALADO"
    echo "== Backup reinstalado em $BACKUP_INSTALADO (root, 755)"
elif [ ! -f "$BACKUP_INSTALADO" ]; then
    echo "AVISO: o backup ainda não está instalado em $BACKUP_INSTALADO. Veja SERVIDOR.md, etapa 9.2:"
    echo "       sudo install -o root -g root -m 755 $(pwd)/backup.sh $BACKUP_INSTALADO"
elif ! cmp -s backup.sh "$BACKUP_INSTALADO"; then
    echo "AVISO: o backup.sh mudou nesta versão; o cron e o publicar.ps1 ainda usam a cópia antiga. Confira e reinstale:"
    echo "       diff $BACKUP_INSTALADO $(pwd)/backup.sh"
    echo "       sudo install -o root -g root -m 755 $(pwd)/backup.sh $BACKUP_INSTALADO"
fi
docker compose ps
