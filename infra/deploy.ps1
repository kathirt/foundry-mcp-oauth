# ────────────────────────────────────────────────────────────
# Deploy MCP OAuth Demo to Azure Container Apps + Entra ID app registration
#
# Prerequisites:
#   - Azure CLI (az) logged in
#   - Docker installed (only for local testing; ACR builds remotely)
#
# Usage:
#   .\infra\deploy.ps1
#   .\infra\deploy.ps1 -ResourceGroup "my-rg" -Location "westus2"
# ────────────────────────────────────────────────────────────
param(
    [string]$ResourceGroup = "mcp-oauth-demo-rg",
    [string]$Location = "eastus2",
    [string]$AcrName = "",
    [string]$AcaEnvName = "mcp-oauth-demo-env"
)

$ErrorActionPreference = "Stop"

# Generate a unique ACR name if not provided
if (-not $AcrName) {
    $suffix = -join ((48..57) + (97..102) | Get-Random -Count 8 | ForEach-Object { [char]$_ })
    $AcrName = "mcpoauthdemo$suffix"
}

$ImageName = "mcp-oauth-demo"
$ImageTag = "latest"

Write-Host "`n==============================================`n  MCP OAuth Demo — Azure Deployment`n==============================================" -ForegroundColor Cyan

# ── Step 1: Create resource group ──────────────────────────
Write-Host "`n[1/7] Creating resource group: $ResourceGroup" -ForegroundColor Yellow
az group create --name $ResourceGroup --location $Location --output none
if ($LASTEXITCODE -ne 0) { throw "Failed to create resource group" }

# ── Step 2: Create Azure Container Registry ────────────────
Write-Host "[2/7] Creating Azure Container Registry: $AcrName" -ForegroundColor Yellow
az acr create `
    --resource-group $ResourceGroup `
    --name $AcrName `
    --sku Basic `
    --admin-enabled true `
    --output none
if ($LASTEXITCODE -ne 0) { throw "Failed to create ACR" }

$AcrLoginServer = az acr show --name $AcrName --query loginServer -o tsv
Write-Host "  ACR: $AcrLoginServer"

# ── Step 3: Build and push container image ─────────────────
Write-Host "[3/7] Building and pushing container image via ACR" -ForegroundColor Yellow
$mcpServerPath = Join-Path $PSScriptRoot "..\mcp-server"
az acr build `
    --registry $AcrName `
    --image "${ImageName}:${ImageTag}" `
    --platform linux/amd64 `
    $mcpServerPath
if ($LASTEXITCODE -ne 0) { throw "Failed to build/push image" }

# ── Step 4: Register Entra ID application ──────────────────
Write-Host "[4/7] Registering Entra ID application for OAuth" -ForegroundColor Yellow
$AppName = "mcp-oauth-demo-app"

# Check if app already exists
$AppId = az ad app list --display-name $AppName --query "[0].appId" -o tsv 2>$null
if (-not $AppId) {
    $AppId = az ad app create `
        --display-name $AppName `
        --sign-in-audience AzureADMyOrg `
        --query appId -o tsv
    if ($LASTEXITCODE -ne 0) { throw "Failed to create app registration" }
    Write-Host "  Created new app registration: $AppId"
} else {
    Write-Host "  Using existing app registration: $AppId"
}

# Add API scope
$ScopeId = [guid]::NewGuid().ToString()
$apiBody = @{
    oauth2PermissionScopes = @(
        @{
            id = $ScopeId
            adminConsentDisplayName = "Access MCP Server"
            adminConsentDescription = "Allow access to MCP server tools"
            userConsentDisplayName = "Access MCP Server"
            userConsentDescription = "Allow access to MCP server tools"
            isEnabled = $true
            type = "User"
            value = "user_impersonation"
        }
    )
} | ConvertTo-Json -Depth 5 -Compress

try {
    az ad app update --id $AppId `
        --identifier-uris "api://$AppId" `
        --set "api=$apiBody" 2>$null
} catch {
    Write-Host "  (Scope may already exist — continuing)"
}

$TenantId = az account show --query tenantId -o tsv
Write-Host "  Tenant ID: $TenantId"

# ── Step 5: Create Container Apps Environment ──────────────
Write-Host "[5/7] Creating Container Apps Environment" -ForegroundColor Yellow
az containerapp env create `
    --name $AcaEnvName `
    --resource-group $ResourceGroup `
    --location $Location `
    --output none
if ($LASTEXITCODE -ne 0) { throw "Failed to create Container Apps environment" }

$AcrPassword = az acr credential show --name $AcrName --query "passwords[0].value" -o tsv

# ── Step 6: Deploy container apps (4 auth modes) ──────────
Write-Host "[6/7] Deploying 4 container app instances" -ForegroundColor Yellow

$AuthModes = @{
    "no-auth"     = "none"
    "apikey"      = "apikey"
    "oauth-bug"   = "oauth"
    "oauth-fixed" = "oauth_fixed"
}

foreach ($entry in $AuthModes.GetEnumerator()) {
    $AppSuffix = $entry.Key
    $AuthMode = $entry.Value
    $AppFullName = "mcp-demo-$AppSuffix"

    Write-Host "  Deploying: $AppFullName (AUTH_MODE=$AuthMode)"

    $envVars = @("AUTH_MODE=$AuthMode")
    if ($AuthMode -eq "apikey") {
        $envVars += "API_KEY=demo-api-key-12345"
    }
    if ($AuthMode -like "oauth*") {
        $envVars += "OAUTH_TENANT_ID=$TenantId"
        $envVars += "OAUTH_CLIENT_ID=$AppId"
        $envVars += "OAUTH_AUDIENCE=$AppId"
    }

    az containerapp create `
        --name $AppFullName `
        --resource-group $ResourceGroup `
        --environment $AcaEnvName `
        --image "$AcrLoginServer/${ImageName}:${ImageTag}" `
        --registry-server $AcrLoginServer `
        --registry-username $AcrName `
        --registry-password $AcrPassword `
        --target-port 8080 `
        --ingress external `
        --min-replicas 0 `
        --max-replicas 1 `
        --env-vars @envVars `
        --output none
    if ($LASTEXITCODE -ne 0) { Write-Warning "Failed to deploy $AppFullName" }
}

# ── Step 7: Print summary ─────────────────────────────────
Write-Host "`n[7/7] Deployment complete!" -ForegroundColor Green
Write-Host "==============================================" -ForegroundColor Cyan
Write-Host "  Deployed Container Apps:" -ForegroundColor Cyan
Write-Host "==============================================" -ForegroundColor Cyan

$urls = @{}
foreach ($entry in $AuthModes.GetEnumerator()) {
    $AppFullName = "mcp-demo-$($entry.Key)"
    $Fqdn = az containerapp show `
        --name $AppFullName `
        --resource-group $ResourceGroup `
        --query "properties.configuration.ingress.fqdn" -o tsv
    $url = "https://$Fqdn/mcp"
    $urls[$entry.Key] = $url
    Write-Host "  $($entry.Key): $url"
}

Write-Host ""
Write-Host "  Entra ID App: $AppId"
Write-Host "  Tenant ID:    $TenantId"
Write-Host ""
Write-Host "  To test remotely, update .env with the URLs above and run:"
Write-Host "    python scripts/test_scenarios.py"
Write-Host ""
Write-Host "  To cleanup:" -ForegroundColor Red
Write-Host "    az group delete --name $ResourceGroup --yes" -ForegroundColor Red
