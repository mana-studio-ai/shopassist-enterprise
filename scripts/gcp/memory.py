"""Module 8.6 : active la Memory Bank de l'orchestrateur (Agent Runtime) et la branche sur le graphe.

La Memory Bank appartient au runtime de l'orchestrateur : on écrit son nom dans .env (MEMORY_BANK_ENGINE), puis
on met à jour l'orchestrateur, qui la lit au démarrage. Réglages (sujets, durée de vie) : console, onglet Memory Bank.
"""
import os
import subprocess
import sys
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")
import agentplatform

ROOT = Path(__file__).parents[2]
env = dict(l.split("=", 1) for l in (ROOT / ".env").read_text().splitlines() if "=" in l and not l.startswith("#"))
project, region = env["GOOGLE_CLOUD_PROJECT"], env.get("GCP_REGION", "europe-west1")
client = agentplatform.Client(project=project, location=region)
orch = next(r for r in client.runtimes.list() if r.api_resource.display_name == "orchestrator")
name = orch.api_resource.name
lines = [l for l in (ROOT / ".env").read_text().splitlines() if not l.startswith("MEMORY_BANK_ENGINE=")]
(ROOT / ".env").write_text("\n".join(lines + [f"MEMORY_BANK_ENGINE={name}"]) + "\n")
print("Memory Bank : celle du runtime de l'orchestrateur")
sys.exit(subprocess.call([sys.executable, str(ROOT / "scripts/gcp/deploy_agents.py"), "--only", "orchestrator",
                          "--update"]))
