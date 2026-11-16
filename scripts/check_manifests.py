"""Vérifie que chaque agent.manifest.yaml correspond au code (empreinte du prompt, version de la carte). Utilisé en CI."""
import hashlib
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
fail = 0
for m in sorted(ROOT.glob("agents/*/agent.manifest.yaml")):
    man = yaml.safe_load(m.read_text())
    prompt = m.parent / man["prompt"]["file"]
    sha = hashlib.sha256(prompt.read_bytes()).hexdigest()
    ok_prompt = sha == man["prompt"]["sha256"]
    server = next(m.parent.glob("*_agent/server.py")).read_text()
    card = re.search(r'VERSION = "([\d.]+)"', server)
    ok_card = card and card.group(1) == str(man["agent_card_version"])
    fail |= not (ok_prompt and ok_card)
    print(f"{'OK  ' if ok_prompt and ok_card else 'FAIL'} {man['name']:<8} v{man['version']}  prompt={'ok' if ok_prompt else 'empreinte différente'}"
          f"  carte={'ok' if ok_card else 'version différente'}")
sys.exit(fail)
