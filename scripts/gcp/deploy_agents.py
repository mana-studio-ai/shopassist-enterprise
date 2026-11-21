"""Déploie Commandes, Remboursement, Analyste et l'orchestrateur sur Agent Runtime (module 8.5).

Agent Runtime accepte n'importe quel conteneur qui écoute sur le port 8080 (« bring your own container ») : on
reprend les images des agents, construites par Cloud Build dans Artifact Registry, puis on crée un runtime par
image avec le SDK google-cloud-agentplatform. Chaque agent reste un serveur A2A, joint par l'API de base du
runtime (…/reasoningEngines/<id>/api/), avec un jeton Google.

L'agent Connaissance (ADK) est déployé à part : make gcp-deploy-knowledge (adk deploy agent_engine).
"""
import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import warnings
warnings.filterwarnings("ignore")

import agentplatform

ROOT = Path(__file__).parents[2]
AGENTS = {   # nom : (Dockerfile, variables propres à l'agent)
    "orders": ("agents/orders-strands/Dockerfile", {"EMBEDDED_MCP": "true"}),
    "refund": ("agents/refund-maf/Dockerfile", {"EMBEDDED_MCP": "true"}),
    "analyst": ("agents/analyst/Dockerfile", {}),
    "orchestrator": ("core/orchestrator/Dockerfile", {"AGENTS_CATALOG": "/src/config/agents.gcp.yaml"}),
}


def env(name, default=None):
    """Valeur lue dans .env (à jour pendant le déploiement), sinon dans l'environnement.

    make exporte le .env au démarrage : les URL écrites en cours de route ne sont pas dans os.environ."""
    for line in (ROOT / ".env").read_text().splitlines():
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1].strip().strip('"')
    return os.getenv(name, default)


def set_env(name, value):
    path = ROOT / ".env"
    lines = [l for l in path.read_text().splitlines() if not l.startswith(f"{name}=")] + [f"{name}={value}"]
    path.write_text("\n".join(lines) + "\n")


ap = argparse.ArgumentParser()
ap.add_argument("--only", nargs="*", default=list(AGENTS))
ap.add_argument("--tag", help="réutiliser des images déjà construites (sans Cloud Build)")
ap.add_argument("--update", action="store_true", help="mettre à jour les runtimes existants (même URL)")
ap.add_argument("--min-instances", type=int, default=0, help="0 : démarrage à la demande (coût nul au repos)")
args = ap.parse_args()

project, region = env("GOOGLE_CLOUD_PROJECT"), env("GCP_REGION", "europe-west1")
number = subprocess.run(["gcloud", "projects", "describe", project, "--format=value(projectNumber)"],
                        capture_output=True, text=True).stdout.strip()
repo = f"{region}-docker.pkg.dev/{project}/shopassist"
masks = [(project, "<projet>"), (number, "<n° projet>")]


def show(text):
    for value, label in masks:
        text = text.replace(value, label)
    print(text, flush=True)


def run(cmd, **kw):
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, **kw)
    if r.returncode:
        show(r.stdout[-2000:] + r.stderr[-2000:])
        sys.exit(r.returncode)
    return r.stdout


def base_url(resource: str) -> str:
    """API de base du runtime : le chemin /api/<x> est relayé tel quel vers /<x> du conteneur."""
    return f"https://{region}-aiplatform.googleapis.com/reasoningEngines/v1/{resource}/api/"


if not run(["gcloud", "artifacts", "repositories", "list", f"--location={region}", "--format=value(name)"]).count("shopassist"):
    run(["gcloud", "artifacts", "repositories", "create", "shopassist", "--repository-format=docker",
         f"--location={region}", "--description=Images ShopAssist (Agent Runtime, Cloud Run)"])
    show(f"Dépôt Artifact Registry créé : {repo}")

# L'agent de service d'Agent Runtime lit les images du dépôt (rôle Artifact Registry Reader sur le dépôt).
run(["gcloud", "artifacts", "repositories", "add-iam-policy-binding", "shopassist", f"--location={region}",
     f"--member=serviceAccount:service-{number}@gcp-sa-aiplatform-re.iam.gserviceaccount.com",
     "--role=roles/artifactregistry.reader", "--condition=None", "--format=none"])

client = agentplatform.Client(project=project, location=region)
common = {"LLM_PROVIDER": "gemini", "CLOUD": "gcp", "GCP_PROJECT": project, "PORT": "8080",   # GOOGLE_CLOUD_* : noms réservés par Agent Runtime
          "GEMINI_LOCATION": env("GEMINI_LOCATION", "eu"), "GEMINI_MODEL_MAIN": env("GEMINI_MODEL_MAIN"),
          "GEMINI_MODEL_SMALL": env("GEMINI_MODEL_SMALL")}
tag = args.tag or time.strftime("%Y%m%d-%H%M")
for name in args.only:
    dockerfile, extra = AGENTS[name]
    image = f"{repo}/{name}:{tag}"
    started = time.time()
    if args.tag == "latest":     # dernière image construite pour cet agent
        tag = run(["gcloud", "artifacts", "docker", "tags", "list", f"{repo}/{name}", "--sort-by=~TAG",
                   "--limit=1", "--format=value(tag)"]).strip().rsplit("/", 1)[-1]
        image = f"{repo}/{name}:{tag}"
    if args.tag:
        show(f"→ {name} : image {name}:{tag} réutilisée")
    # Image Google Cloud : port 8080 (contrat d'Agent Runtime) et dépendances « gcp » en plus de l'observabilité.
    text = (ROOT / dockerfile).read_text().replace("[observability]", "[observability,gcp]")
    # Image de base via le miroir Docker Hub de Google (ECR Public limite les tirages anonymes depuis Cloud Build).
    text = text.replace("public.ecr.aws/docker/library/", "mirror.gcr.io/library/")
    text = re.sub(r"ARG PORT=\d+", "ARG PORT=8080", text).replace("ARG EXTRAS=observability", "ARG EXTRAS=observability,gcp")
    ctx = ROOT / ".gcp-build"; ctx.mkdir(exist_ok=True)      # exclu de Git (.git/info/exclude)
    (ctx / f"{name}.Dockerfile").write_text(text)
    (ctx / "cloudbuild.yaml").write_text(
        "steps:\n- name: gcr.io/cloud-builders/docker\n"
        f"  args: [build, -f, .gcp-build/{name}.Dockerfile, -t, {image}, .]\n"
        f"images: [{image}]\n")
    if not args.tag:
      run(["gcloud", "builds", "submit", f"--region={region}", "--config=.gcp-build/cloudbuild.yaml", "--quiet", "."])
      show(f"→ {name} : image construite par Cloud Build en {time.time() - started:.0f} s")
    variables = {**common, **extra}
    if name == "orchestrator":
        for agent in ("orders", "knowledge", "refund", "analyst"):
            variables[f"GCP_AGENT_{agent.upper()}_URL"] = env(f"GCP_AGENT_{agent.upper()}_URL", "")
        variables["MEMORY_BANK_ENGINE"] = env("MEMORY_BANK_ENGINE", "")   # make gcp-memory (module 8.6)
    started = time.time()
    config = {"display_name": name, "description": f"ShopAssist {name} (conteneur A2A)",
              "container_spec": {"image_uri": image},
              "env_vars": {k: v for k, v in variables.items() if v and k != "PORT"},
              "min_instances": args.min_instances, "max_instances": 2, "labels": {"project": "shopassist"}}
    existing = [r for r in client.runtimes.list() if r.api_resource.display_name == name] if args.update else []
    if existing:
        runtime = client.runtimes.update(name=existing[0].api_resource.name, config=config)
        show(f"  runtime mis à jour en {time.time() - started:.0f} s : {runtime.api_resource.name}")
    else:
        runtime = client.runtimes.create(config=config)
    resource = runtime.api_resource.name
    url = base_url(resource)
    set_env(f"GCP_AGENT_{name.upper()}_URL", url)
    if not existing:
        show(f"  runtime créé en {time.time() - started:.0f} s : {resource}")
print("Agents déployés :", ", ".join(args.only))
