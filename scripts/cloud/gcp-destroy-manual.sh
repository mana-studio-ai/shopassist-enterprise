#!/usr/bin/env bash
# Détruit la version manuelle Google Cloud (module 8.9). Le projet et le bucket de state sont conservés.
set -uo pipefail
P="${GOOGLE_CLOUD_PROJECT:?GOOGLE_CLOUD_PROJECT requis}"; R="${GCP_REGION:-europe-west1}"
python3 - "$P" "$R" << 'PY'
import sys
from google.cloud import agentplatform
c = agentplatform.Client(project=sys.argv[1], location=sys.argv[2])
for e in c.agent_engines.list():
    if e.api_resource.display_name in ("orchestrator", "orders", "knowledge", "refund", "analyst"):
        c.agent_engines.delete(name=e.api_resource.name, force=True); print("  agent", e.api_resource.display_name)
PY
gcloud run services delete shopassist-api --region "$R" --quiet && echo "  Cloud Run shopassist-api"
firebase hosting:sites:delete "shopassist-console-$P" --project "$P" --force 2>/dev/null && echo "  site Firebase"
gcloud model-armor templates delete shopassist-armor --location "$R" --quiet && echo "  modèle Model Armor"
gcloud beta agent-platform gateways delete shopassist-gateway --location "$R" --quiet 2>/dev/null && echo "  Agent Gateway"
python3 -c "
import vertexai; from vertexai import rag
vertexai.init(project='$P', location='$R')
[rag.delete_corpus(c.name) or print('  corpus', c.display_name) for c in rag.list_corpora() if c.display_name=='shopassist-kb']"
POLICY=$(gcloud access-context-manager policies list --format='value(name)' 2>/dev/null | head -1)
[ -n "$POLICY" ] && gcloud access-context-manager perimeters delete shopassist --policy "$POLICY" --quiet 2>/dev/null && echo "  périmètre VPC-SC"
echo "Terminé."
