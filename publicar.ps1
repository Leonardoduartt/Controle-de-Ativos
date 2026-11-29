# Publica o CÓDIGO desta pasta no servidor Linux (Docker) a partir do Windows. Veja SERVIDOR.md.
#
#   Atualizar o código:      .\publicar.ps1 -Servidor admin@192.168.1.50
#   Só gerar o pacote:       .\publicar.ps1 -SoPacote C:\caminho\codigo.tar.gz     (confere, não envia)
#
# Envia só código (regras em pacote.ps1). No servidor, .env, secrets/ e saida/ NUNCA são sobrescritos:
# o pacote não os contém e a extração também os exclui. Antes de trocar a versão, o servidor faz um backup
# cifrado (sudo backup.sh) em /srv/backups/termo-ativos-pre-atualizacao; se ele falhar, nada é atualizado.
#
# Primeira instalação com os dados desta máquina (termos, usuários, auditoria): migrar_dados.ps1, separado.
#
# Requer o OpenSSH do Windows (ssh/scp, já vem no Windows 10/11) e acesso por chave ao servidor.

param(
    [string]$Servidor,                                   # usuario@ip-ou-nome
    [string]$Pasta = "/srv/termo-ativos",
    [string]$SoPacote,
    [switch]$SemBackup,                                   # pula o backup cifrado antes de atualizar (não recomendado)
    [switch]$PrimeiraVez                                 # mantido só para avisar da mudança
)

$ErrorActionPreference = "Stop"
$raiz = $PSScriptRoot
. (Join-Path $raiz "pacote.ps1")
if ($PrimeiraVez) {
    throw "-PrimeiraVez não existe mais: publicar.ps1 envia só código. Para levar os dados, use migrar_dados.ps1 (SERVIDOR.md, etapa 6)."
}
if (-not $SoPacote -and -not $Servidor) { throw "Informe -Servidor usuario@servidor (ou -SoPacote arquivo.tar.gz)." }
if ($Pasta -notmatch '^/[A-Za-z0-9._/-]+$') { throw "Pasta inválida: $Pasta" }

function New-PacoteCodigo([string]$Arquivo) {
    $lista = [IO.Path]::GetTempFileName()
    try {
        $arquivos = @(Get-ArquivosDoCodigo $raiz)
        [IO.File]::WriteAllLines($lista, $arquivos, (New-Object Text.UTF8Encoding $false))
        tar -czf $Arquivo -C $raiz -T $lista
        if ($LASTEXITCODE) { throw "Falha ao empacotar o código." }
    } finally { Remove-Item $lista -Force -ErrorAction SilentlyContinue }
    $entradas = @(tar -tzf $Arquivo)
    if ($LASTEXITCODE) { throw "O pacote gerado não abre." }
    Assert-PacoteLimpo $entradas $Arquivo
    return $entradas.Count
}

if ($SoPacote) {
    $SoPacote = [IO.Path]::GetFullPath($SoPacote)
    $n = New-PacoteCodigo $SoPacote
    Write-Host "Pacote conferido: $SoPacote ($n arquivos, só código). Nada foi enviado."
    return
}

$tmp = Join-Path ([IO.Path]::GetTempPath()) ("termo-ativos-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
New-Item -ItemType Directory $tmp | Out-Null
try {
    # 1) pacote do código: sem senhas, sem dados de colaboradores e sem lixo do Windows
    $codigo = Join-Path $tmp "codigo.tar.gz"
    New-PacoteCodigo $codigo | Out-Null

    # 2) envio para uma pasta temporária no servidor
    $remoto_tmp = "/tmp/termo-ativos-publicar-$PID"
    ssh $Servidor "mkdir -p $remoto_tmp && chmod 700 $remoto_tmp"
    if ($LASTEXITCODE) { throw "Sem acesso SSH a $Servidor." }
    scp -q $codigo "${Servidor}:$remoto_tmp/"
    if ($LASTEXITCODE) { throw "Falha no envio por scp." }

    # 3) no servidor: backup, código novo (sem tocar .env, secrets/ e saida/) e rebuild do container
    $script = @"
set -e
# código legível (a imagem copia os arquivos como root e o app roda sem root); dados e chaves não vêm aqui
umask 022
P='$Pasta'; T='$remoto_tmp'; SEM_BACKUP='$(if ($SemBackup) { "1" } else { "0" })'
trap 'rm -rf "`$T"' EXIT
[ -d "`$P" ] && [ -w "`$P" ] || { echo "ERRO: crie a pasta no servidor: sudo mkdir -p `$P && sudo chown `$(id -un): `$P"; exit 1; }
cd "`$P"
if [ -f .env ] && [ -d saida ] && [ -f backup.sh ]; then
    if [ "`$SEM_BACKUP" = 1 ]; then
        echo '== AVISO: atualizando SEM backup antes (-SemBackup)'
    else
        echo '== Backup cifrado antes de atualizar'
        # root: saida/ e secrets/ são do usuário do app (600). Liberado sem senha só para a cópia instalada do
        # backup, dono root, que o seu usuário não edita (SERVIDOR.md, 9.2). Servidor ainda sem ela: usa a antiga.
        B=/usr/local/sbin/termo-ativos-backup
        if [ ! -x "`$B" ]; then
            echo "AVISO: `$B não instalado; usando `$P/backup.sh. Instale (SERVIDOR.md, etapa 9.2)."
            B="`$P/backup.sh"
        fi
        sudo -n "`$B" /srv/backups/termo-ativos-pre-atualizacao || {
            echo 'ERRO: o backup antes de atualizar falhou; NADA foi atualizado.'
            echo '      Sem "sudo sem senha" para /usr/local/sbin/termo-ativos-backup? Veja SERVIDOR.md, etapa 9.2.'
            echo '      Para atualizar mesmo assim (não recomendado): publicar.ps1 ... -SemBackup'
            exit 1
        }
    fi
fi
echo '== Código novo'
tar -xzf "`$T/codigo.tar.gz" -C "`$P" --no-same-owner \
    --exclude=.env --exclude='.env.bak*' --exclude=secrets --exclude=saida --exclude=chave_sessao --exclude=usuarios.json
sed -i 's/\r`$//' ./*.sh Caddyfile docker-compose.yml
chmod 755 ./*.sh
mkdir -p saida
[ -f .env ] || { echo "ERRO: falta o .env do servidor: cp .env.example .env && nano .env (SERVIDOR.md, etapa 7)"; exit 1; }
grep -q '^SITE_ENDERECO=.' .env || { echo 'ERRO: defina SITE_ENDERECO no .env do servidor (nano '"`$P"'/.env) e rode ./atualizar.sh'; exit 1; }
./atualizar.sh
"@
    $script | ssh $Servidor "tr -d '\r' | sh -s"
    if ($LASTEXITCODE) { throw "A atualização no servidor falhou (veja as mensagens acima)." }
    Write-Host "`nPublicado em $Servidor ($Pasta)." -ForegroundColor Green
} finally {
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}
