"""Déploie l'agent Connaissance (ADK) sur Agent Runtime avec la commande `adk deploy agent_engine` (vidéo 8.5).

Lit le projet et le corpus dans .env, écrit la configuration de déploiement (variables d'environnement de l'agent),
lance la commande ADK et affiche sa sortie, identifiants du projet masqués pour le tournage.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[2]
AGENT = ROOT / "agents" / "knowledge-adk"


def env(name, default=None):
    if os.getenv(name):
        return os.environ[name]
    for line in (ROOT / ".env").read_text().splitlines():
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1].strip().strip('"')
    return default


project = env("GOOGLE_CLOUD_PROJECT")
region = env("GCP_REGION", "europe-west1")
number = subprocess.run(["gcloud", "projects", "describe", project, "--format=value(projectNumber)"],
                        capture_output=True, text=True).stdout.strip()
# Variables de l'agent : fichier .env du dossier de l'agent, chargé par l'ADK au démarrage sur Agent Runtime
# (la commande ADK réserve env_vars de .agent_engine_config.json à la télémétrie). Aucun secret : ignoré par Git.
agent_env = {"LLM_PROVIDER": "gemini", "CLOUD": "gcp", "KNOWLEDGE_BACKEND": "rag-engine",
             "RAG_CORPUS": env("RAG_CORPUS"), "GEMINI_MODEL_MAIN": env("GEMINI_MODEL_MAIN"),
             "GEMINI_LOCATION": env("GEMINI_LOCATION", "eu"), "GOOGLE_CLOUD_PROJECT": project}
(AGENT / "knowledge_agent" / ".env").write_text("".join(f"{k}={v}\n" for k, v in agent_env.items()))
cfg = AGENT / "knowledge_agent" / ".agent_engine_config.json"
# AGENT_IDENTITY=1 : une identité d'agent propre (vidéo 9.1), à la place du compte de service par défaut
if os.getenv("AGENT_IDENTITY"):
    cfg.write_text('{"identity_type": "AGENT_IDENTITY"}\n')
else:
    cfg.unlink(missing_ok=True)

cmd = ["uv", "run", "--with", "google-cloud-agentplatform", "adk", "deploy", "agent_engine", f"--project={project}", f"--region={region}",
       "--display_name=knowledge", "--description=Agent Connaissance de ShopAssist", "--otel_to_cloud",
       *sys.argv[1:], "knowledge_agent"]
masks = [(re.escape(project), "<projet>")] + ([(re.escape(number), "<n° projet>")] if number else [])
masks += [(r"/home/[^/\s]+", "~"), (r"/var/www/[^\s]*shopassist-enterprise", ".")]
p = subprocess.Popen(cmd, cwd=AGENT, stdin=subprocess.DEVNULL, env={**os.environ, "PYTHONWARNINGS": "ignore"}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
for line in p.stdout:
    for pat, rep in masks:
        line = re.sub(pat, rep, line)
    print(line, end="", flush=True)
sys.exit(p.wait())
