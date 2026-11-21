"""Module 8.8 : l'API ShopAssist sur Cloud Run, branchée sur l'orchestrateur Agent Runtime.

Image construite par Cloud Build (Dockerfile de l'API, image de base via le miroir Docker de Google), compte de
service dédié sa-shopassist-api (rôle Agent Platform User pour appeler l'orchestrateur), puis gcloud run deploy.
"""
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parents[2]


def env(name, default=None):
    for line in (ROOT / ".env").read_text().splitlines():
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1].strip().strip('"')
    return os.getenv(name, default)


def set_env(name, value):
    path = ROOT / ".env"
    lines = [l for l in path.read_text().splitlines() if not l.startswith(f"{name}=")] + [f"{name}={value}"]
    path.write_text("\n".join(lines) + "\n")


project, region = env("GOOGLE_CLOUD_PROJECT"), env("GCP_REGION", "europe-west1")
number = subprocess.run(["gcloud", "projects", "describe", project, "--format=value(projectNumber)"],
                        capture_output=True, text=True).stdout.strip()


def show(text):
    print(text.replace(project, "<projet>").replace(number, "<n° projet>"), flush=True)


def run(cmd, stream=False):
    if stream:     # sortie de gcloud run deploy affichée telle quelle (identifiants masqués)
        p = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        for line in p.stdout:
            show(line.rstrip("\n"))
        if p.wait():
            sys.exit(p.returncode)
        return ""
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if r.returncode:
        show(r.stdout[-1500:] + r.stderr[-1500:]); sys.exit(r.returncode)
    return r.stdout


sa = f"sa-shopassist-api@{project}.iam.gserviceaccount.com"
if not run(["gcloud", "iam", "service-accounts", "list", f"--filter=email:{sa}", "--format=value(email)"]).strip():
    run(["gcloud", "iam", "service-accounts", "create", "sa-shopassist-api", "--display-name=ShopAssist API (Cloud Run)"])
    show("Compte de service sa-shopassist-api créé")
for attempt in range(8):        # un compte de service tout juste créé met quelques secondes à être visible par IAM
    r = subprocess.run(["gcloud", "projects", "add-iam-policy-binding", project, f"--member=serviceAccount:{sa}",
                        "--role=roles/aiplatform.user", "--condition=None", "--format=none"], capture_output=True, text=True)
    if r.returncode == 0:
        break
    time.sleep(8)
else:
    show(r.stderr[-800:]); sys.exit(1)

image = f"{region}-docker.pkg.dev/{project}/shopassist/api:{time.strftime('%Y%m%d-%H%M')}"
text = (ROOT / "api/Dockerfile").read_text().replace("/src/core/orchestrator ", "/src/core/orchestrator[gcp] ")
ctx = ROOT / ".gcp-build"; ctx.mkdir(exist_ok=True)
(ctx / "api.Dockerfile").write_text(text)
(ctx / "cloudbuild.yaml").write_text(
    "steps:\n- name: gcr.io/cloud-builders/docker\n"
    f"  args: [build, -f, .gcp-build/api.Dockerfile, --build-arg, BASE_IMAGE=mirror.gcr.io/library/python:3.12-slim, -t, {image}, .]\n"
    f"images: [{image}]\n")
started = time.time()
run(["gcloud", "builds", "submit", f"--region={region}", "--config=.gcp-build/cloudbuild.yaml", "--quiet", "."])
show(f"Image de l'API construite par Cloud Build en {time.time() - started:.0f} s")

orchestrator = env("GCP_AGENT_ORCHESTRATOR_URL", "").rstrip("/")
run(["gcloud", "run", "deploy", "shopassist-api", f"--image={image}", f"--region={region}",
     f"--service-account={sa}", "--allow-unauthenticated", "--min-instances=0", "--max-instances=2",
     "--labels=project=shopassist",
     f"--set-env-vars=CLOUD=gcp,GCP_PROJECT={project},ORCHESTRATOR_URL={orchestrator},CORS_ORIGINS=*"], stream=True)
url = run(["gcloud", "run", "services", "describe", "shopassist-api", f"--region={region}", "--format=value(status.url)"]).strip()
set_env("GCP_API_URL", url)
show(f"API : {url}")
