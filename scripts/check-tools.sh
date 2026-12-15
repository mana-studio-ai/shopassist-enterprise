#!/usr/bin/env bash
# Vérifie les outils du poste (module 0.5) : une ligne verte par outil, rouge s'il manque.
ok() { printf "\033[32m✔\033[0m %-10s %s\n" "$1" "$2"; }
ko() { printf "\033[31m✘\033[0m %-10s à installer : %s\n" "$1" "$2"; FAIL=1; }
check() { if command -v "$1" >/dev/null 2>&1; then ok "$1" "$($2 2>&1 | head -1)"; else ko "$1" "$3"; fi; }
FAIL=0
check aws "aws --version" "https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html"
check az "az version --query \"\\\"azure-cli\\\"\" -o tsv" "https://learn.microsoft.com/cli/azure/install-azure-cli"
check gcloud "gcloud --version" "https://cloud.google.com/sdk/docs/install"
check terraform "terraform version" "https://developer.hashicorp.com/terraform/install"
check docker "docker --version" "https://docs.docker.com/get-docker/"
check uv "uv --version" "https://docs.astral.sh/uv/"
check node "node --version" "https://nodejs.org/"
check agentcore "agentcore --version" "npm install -g @aws/agentcore"
check azd "azd version" "https://aka.ms/azd-install"
# Extensions az (containerapp, application-insights…) : l'Azure CLI installé par « uv tool » n'a pas pip.
if command -v az >/dev/null 2>&1; then
  AZ_PY=$(az --version 2>/dev/null | sed -n "s/^Python location '\(.*\)'$/\1/p")
  if [ -n "$AZ_PY" ] && "$AZ_PY" -c "import pip" >/dev/null 2>&1; then ok "az-ext" "pip présent (extensions installables)"
  else ko "az-ext" "pip absent du Python d'az : uv pip install --python \"\$(az --version | sed -n \"s/^Python location '\\(.*\\)'\$/\\1/p\")\" pip"; fi
fi
exit $FAIL
