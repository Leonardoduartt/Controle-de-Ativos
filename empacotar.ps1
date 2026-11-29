# Gera um .zip só com o CÓDIGO do sistema, para levar a outra máquina Windows.
#
# NÃO leva (regras em pacote.ps1): .env, secrets/, saida/ (termos, usuários, senhas, auditoria), chave_sessao,
# usuarios.json, .venv, .git, __pycache__. Na outra máquina: copie .env.example para .env, preencha as chaves
# e rode  .venv\Scripts\python.exe segredos.py proteger  (as chaves dpapi: daqui não abrem lá).
# Levar DADOS (CPF/RG) é outro fluxo, explícito: migrar_dados.ps1.
#
# Uso:  powershell -ExecutionPolicy Bypass -File empacotar.ps1 [-Destino C:\caminho\arquivo.zip]

param(
    [string]$Destino = (Join-Path ([Environment]::GetFolderPath("Desktop")) "termo-ativos-portatil.zip")
)

$ErrorActionPreference = "Stop"
$raiz = $PSScriptRoot
. (Join-Path $raiz "pacote.ps1")

Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
$Destino = [IO.Path]::GetFullPath($Destino)
if (Test-Path $Destino) { Remove-Item $Destino -Force }
$destinoRel = if ($Destino.StartsWith($raiz + '\')) { $Destino.Substring($raiz.Length + 1) -replace '\\', '/' } else { '' }

$arquivos = @(Get-ArquivosDoCodigo $raiz -Ignorar @($destinoRel))
$zip = [IO.Compression.ZipFile]::Open($Destino, "Create")
try {
    foreach ($rel in $arquivos) {
        [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, (Join-Path $raiz $rel), "termo-ativos/$rel") | Out-Null
    }
} finally { $zip.Dispose() }

# confere o que REALMENTE ficou no zip
$z = [IO.Compression.ZipFile]::OpenRead($Destino)
try { $entradas = @($z.Entries | ForEach-Object FullName) } finally { $z.Dispose() }
Assert-PacoteLimpo $entradas $Destino

Write-Host "Pronto: $Destino ($($entradas.Count) arquivos, só código)."
Write-Host "Na outra máquina: extraia, copie .env.example para .env, preencha as chaves, rode"
Write-Host "  .venv\Scripts\python.exe segredos.py proteger   e dê dois cliques em iniciar_windows.bat."
