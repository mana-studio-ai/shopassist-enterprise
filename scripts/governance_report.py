"""Registre consolidé des agents des trois clouds (module 15.4) : propriétaire, version, évaluations, revues."""
from datetime import date, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
REGISTRY = yaml.safe_load((ROOT / "config" / "governance.yaml").read_text())["agents"]
today = date.today()
print("| Agent | Cloud | Propriétaire | Version | Dernière évaluation | Dernier red teaming | Prochaine revue |")
print("|---|---|---|---|---|---|---|")
late = 0
for name, a in REGISTRY.items():
    review = date.fromisoformat(str(a["last_access_review"])) + timedelta(days=a.get("review_every_days", 90))
    flag = " ⚠ en retard" if review < today else ""
    late += review < today
    print(f"| {name} | {a['cloud']} | {a['owner']} | {a['version']} | {a['last_eval']} | {a['last_redteam']} | {review}{flag} |")
print(f"\n{late} revue(s) d'accès en retard.")
