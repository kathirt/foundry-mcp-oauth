#!/usr/bin/env bash
# Generate .env file from .env.example with prompts for missing values
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(dirname "$SCRIPT_DIR")"
ENV_FILE="$ROOT_DIR/.env"
EXAMPLE_FILE="$ROOT_DIR/.env.example"

if [ -f "$ENV_FILE" ]; then
  echo ".env already exists. To regenerate, delete it first."
  exit 0
fi

echo "Generating .env from .env.example..."
cp "$EXAMPLE_FILE" "$ENV_FILE"

# Try to auto-fill tenant ID from Azure CLI
if command -v az &>/dev/null; then
  TENANT_ID=$(az account show --query tenantId -o tsv 2>/dev/null || echo "")
  if [ -n "$TENANT_ID" ]; then
    sed -i "s|<your-entra-tenant-id>|$TENANT_ID|g" "$ENV_FILE"
    echo "  Auto-filled OAUTH_TENANT_ID=$TENANT_ID"
  fi
fi

echo "  Edit $ENV_FILE to fill in remaining values."
echo "  Done."
