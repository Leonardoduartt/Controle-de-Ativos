# Publica a versão atual do código no servidor (rodar na pasta do projeto, no servidor).
# Os termos em saida/ e o .env não são tocados.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path .env)) { throw "Falta o arquivo .env (copie de .env.example e preencha)." }
if (-not (Test-Path secrets\secret_key) -or -not (Get-Content secrets\secret_key -Raw).Trim()) {
    throw "Falta a SECRET_KEY em secrets\secret_key. Rode: python migrar_segredos.py --dry-run (veja SERVIDOR.md)."
}
if (Test-Path .git) { git pull --ff-only }
docker compose up -d --build
docker image prune -f | Out-Null
docker compose ps
