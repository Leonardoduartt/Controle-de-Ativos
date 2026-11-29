# Migração ÚNICA dos dados desta máquina (saida/) para o servidor Linux. Separada da publicação do código.
#
#   Ver o que seria enviado (nada sai daqui):  .\migrar_dados.ps1 -Servidor admin@192.168.1.50 -DryRun
#   Enviar (pede confirmação):                 .\migrar_dados.ps1 -Servidor admin@192.168.1.50
#   Enviar também o .env (sem chaves):          ... -ComEnv
#
# ATENÇÃO: saida/ tem DADOS PESSOAIS (CPF, RG, endereço) de colaboradores, usuários e hashes de senha do login
# e a auditoria. Só rode para a migração oficial, com o servidor já preparado (SERVIDOR.md, etapas 1 a 5).
#
# Garantias:
#   - nunca sobrescreve: se o servidor já tiver dados em saida/ (ou .env, com -ComEnv), nada é extraído;
#   - no servidor, saida/ fica com pastas 700 e arquivos 600, dono = usuário do SSH (o mesmo do ./atualizar.sh);
#   - chave_sessao não vai (no servidor a SECRET_KEY fica em secrets/; quem estiver logado entra de novo);
#   - -ComEnv RECUSA enviar se houver chave em claro no .env: as chaves vão para secrets/ no servidor;
#   - os arquivos temporários (aqui e no servidor) são apagados no fim, com sucesso ou erro.

param(
    [Parameter(Mandatory = $true)][string]$Servidor,
    [string]$Pasta = "/srv/termo-ativos",
    [switch]$DryRun,
    [switch]$ComEnv,
    [switch]$Sim     # não pede confirmação (uso em script)
)

$ErrorActionPreference = "Stop"
$raiz = $PSScriptRoot
if ($Pasta -notmatch '^/[A-Za-z0-9._/-]+$') { throw "Pasta inválida: $Pasta" }
$saida = Join-Path $raiz "saida"
if (-not (Test-Path $saida)) { throw "Não há saida/ em $raiz." }

# mesmas variáveis de segredos.SENSIVEIS
$SENSIVEIS = "SECRET_KEY", "GRAPH_CLIENT_SECRET", "GRAPH_CLIENT_ID", "GRAPH_TENANT_ID", "GROQ_API_KEY",
    "D4SIGN_TOKEN_API", "D4SIGN_CRYPT_KEY", "D4SIGN_HMAC_SECRET", "D4SIGN_WEBHOOK_SEGREDO",
    "D4SIGN_SAFE_UUID", "D4SIGN_FOLDER_UUID"

function Test-EnvSemChaveEmClaro([string]$Caminho) {
    # Devolve os NOMES das chaves em claro (sem prefixo dpapi:). Nunca os valores.
    $emClaro = @()
    foreach ($linha in Get-Content $Caminho -Encoding UTF8) {
        if ($linha -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') {
            $nome, $valor = $Matches[1], $Matches[2].Trim('"').Trim("'")
            if ($SENSIVEIS -contains $nome -and $valor -and -not $valor.StartsWith("dpapi:")) { $emClaro += $nome }
        }
    }
    return $emClaro
}

# ---- 1) o que vai
$arquivos = @(Get-ChildItem $saida -Recurse -File -Force | Where-Object { $_.Name -ne 'chave_sessao' -and $_.Name -ne '.gitkeep' })
$porPasta = $arquivos | Group-Object { $r = $_.FullName.Substring($saida.Length + 1); if ($r.Contains('\')) { $r.Split('\')[0] + '\' } else { '(raiz: termos)' } }
Write-Host "Dados de $saida :" -ForegroundColor Cyan
foreach ($g in $porPasta | Sort-Object Name) {
    "{0,-28} {1,6} arquivo(s) {2,10:N1} MB" -f $g.Name, $g.Count, (($g.Group | Measure-Object Length -Sum).Sum / 1MB)
}
"{0,-28} {1,6} arquivo(s) {2,10:N1} MB" -f "TOTAL", $arquivos.Count, (($arquivos | Measure-Object Length -Sum).Sum / 1MB)
Write-Host "Não vai: saida\acesso\chave_sessao (a SECRET_KEY do servidor fica em secrets/)."

$envLocal = Join-Path $raiz ".env"
if ($ComEnv) {
    if (-not (Test-Path $envLocal)) { throw "Falta o .env em $raiz." }
    $claro = @(Test-EnvSemChaveEmClaro $envLocal)
    if ($claro.Count) {
        throw ("Recusado: o .env tem chave(s) em claro ($($claro -join ', ')). Não envie chaves junto com os dados: " +
               "rode '.venv\Scripts\python.exe segredos.py proteger' ou apague essas linhas e, no servidor, grave-as em secrets/ (SERVIDOR.md, 7.1).")
    }
    Write-Host ".env: vai junto (chaves só criptografadas com DPAPI, que NÃO abrem no Linux: grave-as em secrets/ no servidor)."
}
Write-Warning "Estes arquivos têm CPF, RG e outros dados pessoais. Destino: ${Servidor}:$Pasta/saida (700/600)."

if ($DryRun) { Write-Host "`n-DryRun: nada foi empacotado nem enviado."; return }
if (-not $Sim) {
    $r = Read-Host "Digite ENVIAR para migrar os dados para $Servidor"
    if ($r -cne "ENVIAR") { Write-Host "Cancelado. Nada foi enviado."; return }
}

# ---- 2) empacota e envia
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("termo-ativos-dados-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
New-Item -ItemType Directory $tmp | Out-Null
$remoto_tmp = "/tmp/termo-ativos-dados-$PID"
try {
    $dados = Join-Path $tmp "dados.tar.gz"
    tar -czf $dados -C $raiz --exclude=chave_sessao saida
    if ($LASTEXITCODE) { throw "Falha ao empacotar saida/." }
    $entradas = @(tar -tzf $dados)
    if ($entradas | Where-Object { $_ -notmatch '^saida(/|$)' -or $_ -match '(^|/)chave_sessao$' }) {
        throw "Pacote de dados com item inesperado; nada foi enviado."
    }
    $envios = @($dados)
    if ($ComEnv) { Copy-Item $envLocal (Join-Path $tmp "env"); $envios += (Join-Path $tmp "env") }

    ssh $Servidor "umask 077 && mkdir -p $remoto_tmp && chmod 700 $remoto_tmp"
    if ($LASTEXITCODE) { throw "Sem acesso SSH a $Servidor." }
    scp -q @envios "${Servidor}:$remoto_tmp/"
    if ($LASTEXITCODE) { throw "Falha no envio por scp." }

    $flagEnv = if ($ComEnv) { "1" } else { "0" }
    $script = @"
set -e
umask 077
P='$Pasta'; T='$remoto_tmp'; COM_ENV='$flagEnv'
trap 'rm -rf "`$T"' EXIT
[ -d "`$P" ] && [ -w "`$P" ] || { echo "ERRO: crie a pasta no servidor: sudo mkdir -p `$P && sudo chown `$(id -un): `$P"; exit 1; }
cd "`$P"
if [ -d saida ] && [ -n "`$(find saida -mindepth 1 ! -name .gitkeep -print -quit)" ]; then
    echo '== O servidor JÁ TEM dados em saida/: nada foi extraído (nada sobrescrito).'; exit 1
fi
if [ "`$COM_ENV" = 1 ]; then
    if [ -f .env ]; then echo '== .env já existe no servidor: mantido (o desta máquina NÃO foi instalado)'
    else tr -d '\r' < "`$T/env" > .env && chmod 600 .env && echo '== .env instalado (600)'; fi
fi
tar -xzf "`$T/dados.tar.gz" -C "`$P" --no-same-owner --no-same-permissions
chmod 700 saida
find saida -type d -exec chmod 700 {} +
find saida -type f -exec chmod 600 {} +
echo "== Dados migrados: `$(find saida -type f | wc -l) arquivo(s); pastas 700, arquivos 600, dono `$(id -un)"
"@
    $script | ssh $Servidor "tr -d '\r' | sh -s"
    if ($LASTEXITCODE) { throw "A migração no servidor falhou ou foi recusada (veja as mensagens acima)." }
    Write-Host "`nDados migrados para $Servidor. A partir de agora o servidor é o único lugar oficial dos dados." -ForegroundColor Green
    Write-Host "Próximo passo: SERVIDOR.md, etapa 7 (.env e secrets/), e ./atualizar.sh no servidor."
} finally {
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}
