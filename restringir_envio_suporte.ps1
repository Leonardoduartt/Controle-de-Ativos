# Restringe o aplicativo "Termos Empresa" a enviar e-mail SOMENTE como suporte@empresa.com.br.
# Rodar uma vez, com conta de administrador do Microsoft 365 (abre o login no navegador):
#   pwsh -File .\restringir_envio_suporte.ps1
# Pode rodar de novo: só cria o que ainda não existe. A política leva até 1 hora para valer.

$ErrorActionPreference = "Stop"
# O ID do aplicativo vem do .env (GRAPH_CLIENT_ID): nenhuma chave fica escrita neste arquivo.
$linha = Get-Content (Join-Path $PSScriptRoot ".env") -ErrorAction Stop | Where-Object { $_ -match '^\s*GRAPH_CLIENT_ID\s*=' } | Select-Object -First 1
$AppId = if ($linha) { ($linha -split '=', 2)[1].Trim().Trim('"').Trim("'") } else { "" }
if ($AppId.StartsWith("dpapi:")) {  # .env protegido (python segredos.py proteger): abre só neste usuário/computador
    Add-Type -AssemblyName System.Security -ErrorAction SilentlyContinue
    $AppId = [Text.Encoding]::UTF8.GetString([System.Security.Cryptography.ProtectedData]::Unprotect(
        [Convert]::FromBase64String($AppId.Substring(6)), [Text.Encoding]::UTF8.GetBytes("termo-ativos/.env"), "CurrentUser"))
}
if (-not $AppId) { throw "Preencha GRAPH_CLIENT_ID no .env antes de rodar este script." }
$Caixa = "suporte@empresa.com.br"
$Grupo = "termos-remetentes@empresa.com.br"

Import-Module ExchangeOnlineManagement
Connect-ExchangeOnline -ShowBanner:$false

if (-not (Get-DistributionGroup -Identity $Grupo -ErrorAction SilentlyContinue)) {
    New-DistributionGroup -Name "Termos Empresa - remetentes" -Alias "termos-remetentes" `
        -PrimarySmtpAddress $Grupo -Type Security -Members $Caixa | Out-Null
    # grupo técnico: some do catálogo de endereços e não recebe e-mail de fora
    Set-DistributionGroup -Identity $Grupo -HiddenFromAddressListsEnabled $true -RequireSenderAuthenticationEnabled $true
    Write-Host "Grupo $Grupo criado com $Caixa."
}

if (-not (Get-ApplicationAccessPolicy | Where-Object { $_.AppId -eq $AppId })) {
    New-ApplicationAccessPolicy -AppId $AppId -PolicyScopeGroupId $Grupo -AccessRight RestrictAccess `
        -Description "Termos Empresa: envia e-mail somente como $Caixa" | Out-Null
    Write-Host "Política de acesso criada."
}

Write-Host "`nResultado esperado: suporte@ = Granted; outras caixas = Denied"
Test-ApplicationAccessPolicy -AppId $AppId -Identity $Caixa | Select-Object Mailbox, AccessCheckResult
$outra = Get-Mailbox -RecipientTypeDetails UserMailbox -ResultSize 5 | Where-Object { $_.PrimarySmtpAddress -ne $Caixa } | Select-Object -First 1
if ($outra) { Test-ApplicationAccessPolicy -AppId $AppId -Identity $outra.PrimarySmtpAddress | Select-Object Mailbox, AccessCheckResult }

Disconnect-ExchangeOnline -Confirm:$false
