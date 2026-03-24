#!/usr/bin/env bash
# ────────────────────────────────────────────────────────────
# Deploy MCP server to Azure Container Apps + setup Entra ID app registration
#
# Prerequisites:
#   - Azure CLI (az) logged in
#   - Docker installed
#
# Usage:
#   chmod +x deploy.sh
#   ./deploy.sh
# ────────────────────────────────────────────────────────────
set -euo pipefail

# ── Configuration ──────────────────────────────────────────
RESOURCE_GROUP="${RESOURCE_GROUP:-mcp-oauth-demo-rg}"
LOCATION="${LOCATION:-eastus2}"
ACR_NAME="${ACR_NAME:-mcpoauthdemo$(openssl rand -hex 4)}"
ACA_ENV_NAME="${ACA_ENV_NAME:-mcp-oauth-demo-env}"
IMAGE_NAME="mcp-oauth-demo"
IMAGE_TAG="latest"

echo "=============================================="
echo "  MCP OAuth Demo — Azure Deployment"
echo "=============================================="

# ── Step 1: Create resource group ──────────────────────────
echo -e "\n[1/7] Creating resource group: $RESOURCE_GROUP"
az group create --name "$RESOURCE_GROUP" --location "$LOCATION" --output none

# ── Step 2: Create Azure Container Registry ────────────────
echo "[2/7] Creating Azure Container Registry: $ACR_NAME"
az acr create \
  --resource-group "$RESOURCE_GROUP" \
  --name "$ACR_NAME" \
  --sku Basic \
  --admin-enabled true \
  --output none

ACR_LOGIN_SERVER=$(az acr show --name "$ACR_NAME" --query loginServer -o tsv)
echo "  ACR: $ACR_LOGIN_SERVER"

# ── Step 3: Build and push container image ─────────────────
echo "[3/7] Building and pushing container image"
az acr build \
  --registry "$ACR_NAME" \
  --image "$IMAGE_NAME:$IMAGE_TAG" \
  --platform linux/amd64 \
  ../mcp-server/

# ── Step 4: Register Entra ID application ──────────────────
echo "[4/7] Registering Entra ID application for OAuth"
APP_NAME="mcp-oauth-demo-app"

# Create app registration
APP_ID=$(az ad app create \
  --display-name "$APP_NAME" \
  --sign-in-audience AzureADMyOrg \
  --query appId -o tsv 2>/dev/null || true)

if [ -z "$APP_ID" ]; then
  echo "  App registration already exists or failed. Trying to find existing..."
  APP_ID=$(az ad app list --display-name "$APP_NAME" --query "[0].appId" -o tsv)
fi

echo "  Entra App ID: $APP_ID"

# Add an API scope
SCOPE_ID=$(uuidgen 2>/dev/null || python3 -c "import uuid; print(uuid.uuid4())")
az ad app update --id "$APP_ID" \
  --identifier-uris "api://$APP_ID" \
  --set "api={\"oauth2PermissionScopes\":[{\"id\":\"$SCOPE_ID\",\"adminConsentDisplayName\":\"Access MCP Server\",\"adminConsentDescription\":\"Allow access to MCP server tools\",\"userConsentDisplayName\":\"Access MCP Server\",\"userConsentDescription\":\"Allow access to MCP server tools\",\"isEnabled\":true,\"type\":\"User\",\"value\":\"user_impersonation\"}]}" \
  2>/dev/null || echo "  (Scope may already exist)"

TENANT_ID=$(az account show --query tenantId -o tsv)
echo "  Tenant ID: $TENANT_ID"

# ── Step 5: Create Container Apps Environment ──────────────
echo "[5/7] Creating Container Apps Environment"
az containerapp env create \
  --name "$ACA_ENV_NAME" \
  --resource-group "$RESOURCE_GROUP" \
  --location "$LOCATION" \
  --output none

ACR_PASSWORD=$(az acr credential show --name "$ACR_NAME" --query "passwords[0].value" -o tsv)

# ── Step 6: Deploy container apps (4 auth modes) ──────────
echo "[6/7] Deploying 4 container app instances"

declare -A AUTH_MODES
AUTH_MODES[no-auth]="none"
AUTH_MODES[apikey]="apikey"
AUTH_MODES[oauth-bug]="oauth"
AUTH_MODES[oauth-fixed]="oauth_fixed"

for APP_SUFFIX in "${!AUTH_MODES[@]}"; do
  AUTH_MODE="${AUTH_MODES[$APP_SUFFIX]}"
  APP_FULL_NAME="mcp-demo-${APP_SUFFIX}"
  echo "  Deploying: $APP_FULL_NAME (AUTH_MODE=$AUTH_MODE)"

  ENV_VARS="AUTH_MODE=$AUTH_MODE"
  if [ "$AUTH_MODE" = "apikey" ]; then
    ENV_VARS="$ENV_VARS API_KEY=demo-api-key-12345"
  fi
  if [[ "$AUTH_MODE" == oauth* ]]; then
    ENV_VARS="$ENV_VARS OAUTH_TENANT_ID=$TENANT_ID OAUTH_CLIENT_ID=$APP_ID OAUTH_AUDIENCE=$APP_ID"
  fi

  az containerapp create \
    --name "$APP_FULL_NAME" \
    --resource-group "$RESOURCE_GROUP" \
    --environment "$ACA_ENV_NAME" \
    --image "$ACR_LOGIN_SERVER/$IMAGE_NAME:$IMAGE_TAG" \
    --registry-server "$ACR_LOGIN_SERVER" \
    --registry-username "$ACR_NAME" \
    --registry-password "$ACR_PASSWORD" \
    --target-port 8080 \
    --ingress external \
    --min-replicas 0 \
    --max-replicas 1 \
    --env-vars $ENV_VARS \
    --output none
done

# ── Step 7: Print summary ─────────────────────────────────
echo -e "\n[7/7] Deployment complete!"
echo "=============================================="
echo "  Deployed Container Apps:"
echo "=============================================="

for APP_SUFFIX in "${!AUTH_MODES[@]}"; do
  APP_FULL_NAME="mcp-demo-${APP_SUFFIX}"
  FQDN=$(az containerapp show --name "$APP_FULL_NAME" --resource-group "$RESOURCE_GROUP" --query "properties.configuration.ingress.fqdn" -o tsv)
  echo "  ${APP_SUFFIX}: https://$FQDN/mcp"
done

echo ""
echo "  Entra ID App: $APP_ID"
echo "  Tenant ID:    $TENANT_ID"
echo ""
echo "  To test: Update .env with the URLs above and run:"
echo "    python scripts/test_scenarios.py"
echo ""
echo "  To cleanup:"
echo "    az group delete --name $RESOURCE_GROUP --yes"
