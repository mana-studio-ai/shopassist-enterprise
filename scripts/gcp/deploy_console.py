"""Module 8.8 : la Console ShopAssist sur Firebase Hosting, backend « gcp » = l'API Cloud Run.

Étapes : Firebase ajouté au projet (une fois), site d'hébergement dédié (nom sans identifiant de projet), build de
la Console avec l'adresse de l'API (dist/config.json), puis firebase deploy --only hosting.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[2]
SITE = os.getenv("FIREBASE_SITE", "shopassist-console-eu")


def env(name, default=None):
    for line in (ROOT / ".env").read_text().splitlines():
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1].strip().strip('"')
    return os.getenv(name, default)


project = env("GOOGLE_CLOUD_PROJECT")
api = env("GCP_API_URL")
FB = ["npx", "-y", "firebase-tools@14", "--non-interactive", "--project", project]


def show(text):
    print(text.replace(project, "<projet>"), flush=True)


def run(cmd, cwd=ROOT, check=True, quiet=True):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if check and r.returncode:
        show((r.stdout + r.stderr)[-2000:]); sys.exit(r.returncode)
    return r


if "Error" in run(FB + ["apps:list"], check=False).stdout + run(FB + ["apps:list"], check=False).stderr:
    run(FB + ["projects:addfirebase", project], check=False)
r = run(FB + ["hosting:sites:create", SITE], check=False)
show(f"Site Firebase Hosting : {SITE}" + (" (créé)" if r.returncode == 0 else ""))

run(["npm", "ci", "--silent"], cwd=ROOT / "console")
run(["npm", "run", "build"], cwd=ROOT / "console")
(ROOT / "console/dist/config.json").write_text(json.dumps({"backends": {"gcp": api}}))
show(f"Console construite, backend gcp : {api}")
(ROOT / "console/firebase.json").write_text(json.dumps({"hosting": {"site": SITE, "public": "dist",
    "rewrites": [{"source": "**", "destination": "/index.html"}],
    "headers": [{"source": "/config.json", "headers": [{"key": "Cache-Control", "value": "no-cache"}]}]}}, indent=2))
p = subprocess.Popen(FB + ["deploy", "--only", "hosting"], cwd=ROOT / "console", stdout=subprocess.PIPE,
                     stderr=subprocess.STDOUT, text=True, env={**os.environ, "NODE_NO_WARNINGS": "1"})
for line in p.stdout:
    show(line.rstrip("\n"))
sys.exit(p.wait())
