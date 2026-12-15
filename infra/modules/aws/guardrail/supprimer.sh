#!/usr/bin/env bash
# Supprime un garde-fou Bedrock et attend sa disparition (404). Le 403 pendant la suppression compte comme « en cours ».
# Usage : supprimer.sh <id du garde-fou> <région>
set -uo pipefail
id=$1 region=$2
if ! err=$(aws bedrock delete-guardrail --region "$region" --guardrail-identifier "$id" 2>&1 >/dev/null); then
  case $err in *ResourceNotFoundException*) echo "garde-fou déjà supprimé"; exit 0 ;; esac
  echo "$err" >&2; exit 1
fi
for _ in $(seq 60); do
  sleep 5
  err=$(aws bedrock get-guardrail --region "$region" --guardrail-identifier "$id" 2>&1 >/dev/null) && continue
  case $err in
    *ResourceNotFoundException*) echo "garde-fou supprimé"; exit 0 ;;
    *AccessDenied*) ;;   # suppression en cours, clé KMS déjà détachée
    *) echo "$err" >&2; exit 1 ;;
  esac
done
echo "garde-fou toujours présent après 5 minutes" >&2; exit 1
