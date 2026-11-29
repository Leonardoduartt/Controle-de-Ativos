# Regras únicas do que pode entrar num pacote de CÓDIGO (empacotar.ps1 e publicar.ps1 usam este arquivo).
# Nunca entram: .env (e cópias), secrets/, saida/ (só saida/.gitkeep), .venv/, .git/, __pycache__/, *.pyc,
# chave_sessao, usuarios.json, cópias de saida/ (saida.*, saida-*), backups (*.age, *.sha256) e as chaves
# públicas do backup. Dados de colaboradores e chaves só saem por migrar_dados.ps1, de propósito.
#
# Uso (dentro de outro script):  . (Join-Path $PSScriptRoot "pacote.ps1")

function Test-ItemProibido([string]$Rel) {
    # $Rel: caminho relativo à pasta do projeto, com / ou \
    $r = ($Rel -replace '\\', '/') -replace '^(\./)+', ''
    $nome = ($r -split '/')[-1]
    if ($r -eq 'saida/.gitkeep') { return $false }
    if ($r -match '^(saida|secrets|\.venv|\.git|telas)(/|$)') { return $true }
    if ($r -match '^saida[.-][^/]*(/|$)') { return $true }                     # cópias de saida/ (restauração)
    if ($nome -like '*.age' -or $nome -like '*.sha256' -or $nome -like 'backup-destinatarios*.txt') { return $true }
    if ($r -match '(^|/)__pycache__(/|$)' -or $nome -like '*.pyc') { return $true }
    if ($nome -eq '.env' -or ($nome -like '.env.*' -and $nome -ne '.env.example')) { return $true }
    if ($nome -in @('chave_sessao', 'usuarios.json')) { return $true }
    return $false
}

function Get-ArquivosDoCodigo([string]$Raiz, [string[]]$Ignorar = @()) {
    # Caminhos relativos (com /) de tudo que pode ir no pacote de código
    $raizCheia = (Resolve-Path $Raiz).Path.TrimEnd('\')
    foreach ($arq in Get-ChildItem $raizCheia -Recurse -File -Force) {
        $rel = $arq.FullName.Substring($raizCheia.Length + 1) -replace '\\', '/'
        if ($Ignorar -contains $rel) { continue }
        if (-not (Test-ItemProibido $rel)) { $rel }
    }
}

function Assert-PacoteLimpo([string[]]$Entradas, [string]$Pacote) {
    # Confere a listagem REAL do pacote gerado (última barreira contra vazamento)
    $ruins = @($Entradas | Where-Object { $_ -and -not $_.EndsWith('/') } |
        ForEach-Object { $_ -replace '^termo-ativos/', '' } | Where-Object { Test-ItemProibido $_ })
    if ($ruins.Count) {
        Remove-Item $Pacote -Force -ErrorAction SilentlyContinue
        throw "Pacote recusado e apagado: contém item proibido ($($ruins -join ', '))."
    }
}
