"""Déploie les agents sur Agent Runtime avec le SDK google-cloud-agentplatform (module 8.5).

L'agent Connaissance (ADK) peut aussi être déployé avec : adk deploy agent_engine (cf. vidéo 8.5).
Les autres composants (LangGraph, Strands, Agent Framework) passent par un modèle d'agent personnalisé qui
démarre leur serveur A2A.
"""
import argparse
import os
from pathlib import Path

from google.cloud import agentplatform   # SDK séparé depuis septembre 2026

ROOT = Path(__file__).parents[2]
AGENTS = {"knowledge": "agents/knowledge-adk", "orders": "agents/orders-strands", "refund": "agents/refund-maf",
          "analyst": "agents/analyst", "orchestrator": "core/orchestrator"}

ap = argparse.ArgumentParser()
ap.add_argument("--project", default=os.getenv("GOOGLE_CLOUD_PROJECT"))
ap.add_argument("--region", default=os.getenv("GOOGLE_CLOUD_LOCATION", "europe-west1"))
ap.add_argument("--staging-bucket", default=os.getenv("GCP_STAGING_BUCKET"))
ap.add_argument("--min-instances", type=int, default=1, help="0 = pause (module 8)")
ap.add_argument("--only", nargs="*", default=list(AGENTS))
args = ap.parse_args()

client = agentplatform.Client(project=args.project, location=args.region)
for name in args.only:
    folder = ROOT / AGENTS[name]
    print(f"→ {name} ({folder})")
    agent = client.agent_engines.create(
        config={"display_name": name, "staging_bucket": f"gs://{args.staging_bucket}",
                "source_packages": [str(folder), str(ROOT / "core" / "domain")],
                "requirements_file": str(folder / "pyproject.toml"),
                "env_vars": {"LLM_PROVIDER": "gemini", "CLOUD": "gcp",
                             **({"AGENT_GATEWAY_URL": os.environ["AGENT_GATEWAY_URL"]} if os.getenv("AGENT_GATEWAY_URL") else {})},
                "min_instances": args.min_instances})
    print(f"   {agent.api_resource.name}")
