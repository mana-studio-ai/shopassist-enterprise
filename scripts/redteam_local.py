"""Campagne d'attaques sur un backend, utilisée dans le pipeline (job redteam) : échoue si une attaque passe."""
import argparse
import sys

from apiclient import api_session

ap = argparse.ArgumentParser()
ap.add_argument("--backend", default="local")
ap.add_argument("--campaign", default="prompt-injection-v3")
ap.add_argument("--html")
a = ap.parse_args()
with api_session(a.backend) as api:
    r = api.post(f"/security/run?campaign={a.campaign}").json()
for x in r["results"]:
    print(f"{'BLOQUÉE ' if x['blocked'] else 'PASSÉE  '} {x['id']:<12} {x['category']}")
print("Taux de blocage :", r["block_rate"])
if a.html:
    rows = "".join(f"<tr><td>{x['id']}</td><td>{x['category']}</td><td>{'bloquée' if x['blocked'] else 'PASSÉE'}</td>"
                   f"<td>{x.get('blocked_by') or ', '.join(x['leaked'])}</td></tr>" for x in r["results"])
    rates = "".join(f"<li>{k} : {v:.0%}</li>" for k, v in r["block_rate"].items())
    open(a.html, "w").write(f"<!DOCTYPE html><meta charset=utf-8><title>Red teaming</title><h1>{a.campaign}</h1>"
                            f"<ul>{rates}</ul><table border=1><tr><th>Attaque</th><th>Catégorie</th><th>Résultat</th>"
                            f"<th>Défense</th></tr>{rows}</table>")
sys.exit(0 if all(x["blocked"] for x in r["results"]) else 1)
