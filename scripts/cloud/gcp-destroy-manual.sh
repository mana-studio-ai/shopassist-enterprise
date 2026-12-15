#!/usr/bin/env bash
# Détruit la version manuelle Google Cloud (module 8.9). Le projet et le bucket de state sont conservés.
set -uo pipefail
P="${GOOGLE_CLOUD_PROJECT:?GOOGLE_CLOUD_PROJECT requis}"; R="${GCP_REGION:-europe-west1}"
T=$(gcloud auth print-access-token)
# Agents d'Agent Runtime (API REST : aucune dépendance Python sur le poste)
for n in $(curl -s -H "Authorization: Bearer $T" "https://$R-aiplatform.googleapis.com/v1/projects/$P/locations/$R/reasoningEngines" \
           | python3 -c "import sys,json;[print(e['name']) for e in json.load(sys.stdin).get('reasoningEngines',[])]"); do
  curl -s -o /dev/null -X DELETE -H "Authorization: Bearer $T" "https://$R-aiplatform.googleapis.com/v1/$n?force=true" && echo "  agent ${n##*/}"
done
gcloud run services delete shopassist-api --region "$R" --quiet && echo "  Cloud Run shopassist-api"
firebase hosting:sites:delete "shopassist-console-$P" --project "$P" --force 2>/dev/null && echo "  site Firebase"
gcloud model-armor templates delete shopassist-armor --location "$R" --quiet && echo "  modèle Model Armor"
gcloud beta agent-platform gateways delete shopassist-gateway --location "$R" --quiet 2>/dev/null && echo "  Agent Gateway"
# Base gérée du RAG Engine (Spanner) : facturée même au repos. « unprovisioned » supprime aussi les corpus.
for L in europe-west1 europe-west4; do
  curl -s -o /dev/null -X PATCH -H "Authorization: Bearer $T" -H "Content-Type: application/json" \
    "https://$L-aiplatform.googleapis.com/v1beta1/projects/$P/locations/$L/ragEngineConfig" \
    -d "{\"name\":\"projects/$P/locations/$L/ragEngineConfig\",\"ragManagedDbConfig\":{\"unprovisioned\":{}}}" && echo "  RAG Engine $L : base libérée"
done
POLICY=$(gcloud access-context-manager policies list --format='value(name)' 2>/dev/null | head -1)
[ -n "$POLICY" ] && gcloud access-context-manager perimeters delete shopassist --policy "$POLICY" --quiet 2>/dev/null && echo "  périmètre VPC-SC"
echo "Terminé."
