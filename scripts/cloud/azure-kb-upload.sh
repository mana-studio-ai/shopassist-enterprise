#!/usr/bin/env bash
# Compte de stockage et conteneur « knowledge », envoi des 12 documents (module 6.4)
set -euo pipefail
RG="${AZURE_RG:-rg-shopassist-dev}"; LOC="${AZURE_LOCATION:-swedencentral}"
SA="shopassistkb$(az account show --query id -o tsv | sha1sum | cut -c1-6)"
az storage account create -n "$SA" -g "$RG" -l "$LOC" --sku Standard_LRS --allow-blob-public-access false -o none
az role assignment create --assignee "$(az ad signed-in-user show --query id -o tsv)" --role "Storage Blob Data Contributor" \
  --scope "$(az storage account show -n "$SA" -g "$RG" --query id -o tsv)" -o none || true
az storage container create -n knowledge --account-name "$SA" --auth-mode login -o none
az storage blob upload-batch -d knowledge -s "$(dirname "$0")/../../docs/knowledge" --account-name "$SA" --auth-mode login --overwrite -o none
echo "12 documents envoyés dans $SA/knowledge"
