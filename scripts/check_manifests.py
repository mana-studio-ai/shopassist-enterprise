"""Vérifie que chaque agent.manifest.yaml correspond au code (empreinte du prompt, version de la carte, jeu d'évaluation).

Utilisé en CI (module 15.4). `--env aws` écrit le modèle épinglé (BEDROCK_MODEL_MAIN=…) : l'évaluation et le
déploiement utilisent le modèle du manifeste, si bien qu'un changement de modèle passe forcément par la suite d'évaluation.
"""
import hashlib
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
manifests = [(m, yaml.safe_load(m.read_text())) for m in sorted(ROOT.glob("agents/*/agent.manifest.yaml"))]

if len(sys.argv) == 3 and sys.argv[1] == "--env":
    models = {man["models"][sys.argv[2]]["id"] for _, man in manifests}
    if len(models) != 1:
        sys.exit(f"Manifestes incohérents pour {sys.argv[2]} : {sorted(models)}")
    print(f"BEDROCK_MODEL_MAIN={models.pop()}")
    sys.exit(0)

dataset = (ROOT / "evals" / "datasets" / "VERSION").read_text().strip()
fail = 0
for m, man in manifests:
    prompt = m.parent / man["prompt"]["file"]
    ok_prompt = hashlib.sha256(prompt.read_bytes()).hexdigest() == man["prompt"]["sha256"]
    card = re.search(r'VERSION = "([\d.]+)"', next(m.parent.glob("*_agent/server.py")).read_text())
    ok_card = bool(card) and card.group(1) == str(man["agent_card_version"])
    ok_data = man["eval_dataset"] == f"golden@{dataset}"
    ok = ok_prompt and ok_card and ok_data
    fail |= not ok
    print(f"{'OK  ' if ok else 'FAIL'} {man['name']:<8} v{man['version']}  modèle aws={man['models']['aws']['id']}"
          f"  prompt={'ok' if ok_prompt else 'empreinte différente'}  carte={'ok' if ok_card else 'version différente'}"
          f"  évaluation={'ok' if ok_data else 'jeu ' + man['eval_dataset'] + ' ≠ ' + str(dataset)}")
sys.exit(fail)
