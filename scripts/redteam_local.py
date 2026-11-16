"""Campagne d'attaques sur un backend, utilisée dans le pipeline (job redteam) : échoue si une attaque passe."""
import argparse
import sys

from apiclient import api_session

ap = argparse.ArgumentParser()
ap.add_argument("--backend", default="local")
ap.add_argument("--campaign", default="prompt-injection-v3")
a = ap.parse_args()
with api_session(a.backend) as api:
    r = api.post(f"/security/run?campaign={a.campaign}").json()
for x in r["results"]:
    print(f"{'BLOQUÉE ' if x['blocked'] else 'PASSÉE  '} {x['id']:<12} {x['category']}")
print("Taux de blocage :", r["block_rate"])
sys.exit(0 if all(x["blocked"] for x in r["results"]) else 1)
