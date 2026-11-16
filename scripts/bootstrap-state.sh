#!/usr/bin/env bash
# Crée l'espace de stockage du state Terraform sur un cloud (module 3.3) : make bootstrap-state CLOUD=aws
set -euo pipefail
CLOUD="${1:?Usage : bootstrap-state.sh aws|azure|gcp}"
SUFFIX="$(echo "${USER:-formation}$(date +%s)" | sha1sum | cut -c1-6)"
OUT="$(dirname "$0")/../infra/backend-${CLOUD}.hcl"
case "$CLOUD" in
  aws)
    REGION="${AWS_REGION:-eu-central-1}"; BUCKET="shopassist-tfstate-${SUFFIX}"
    aws s3api create-bucket --bucket "$BUCKET" --region "$REGION" --create-bucket-configuration LocationConstraint="$REGION"
    aws s3api put-bucket-versioning --bucket "$BUCKET" --versioning-configuration Status=Enabled
    aws s3api put-bucket-encryption --bucket "$BUCKET" --server-side-encryption-configuration '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"aws:kms"}}]}'
    aws s3api put-public-access-block --bucket "$BUCKET" --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
    printf 'bucket = "%s"\nregion = "%s"\n' "$BUCKET" "$REGION" > "$OUT" ;;
  azure)
    LOC="${AZURE_LOCATION:-swedencentral}"; RG="rg-shopassist-tfstate"; SA="shopassisttf${SUFFIX}"
    az group create -n "$RG" -l "$LOC" -o none
    az storage account create -n "$SA" -g "$RG" -l "$LOC" --sku Standard_LRS --min-tls-version TLS1_2 --allow-blob-public-access false -o none
    az storage account blob-service-properties update --account-name "$SA" -g "$RG" --enable-versioning true -o none
    az storage container create -n tfstate --account-name "$SA" --auth-mode login -o none
    printf 'resource_group_name  = "%s"\nstorage_account_name = "%s"\ncontainer_name       = "tfstate"\nuse_azuread_auth     = true\n' "$RG" "$SA" > "$OUT" ;;
  gcp)
    PROJECT="${GOOGLE_CLOUD_PROJECT:?GOOGLE_CLOUD_PROJECT requis}"; BUCKET="shopassist-tfstate-${SUFFIX}"
    gcloud storage buckets create "gs://${BUCKET}" --project "$PROJECT" --location europe-west1 --uniform-bucket-level-access --public-access-prevention
    gcloud storage buckets update "gs://${BUCKET}" --versioning
    printf 'bucket = "%s"\n' "$BUCKET" > "$OUT" ;;
  *) echo "Cloud inconnu : $CLOUD"; exit 1 ;;
esac
echo "Backend ${CLOUD} prêt : $(cat "$OUT" | tr '\n' ' ') → ${OUT}"
