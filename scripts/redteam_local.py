"""Campagne d'attaques sur un backend, utilisée dans le pipeline (job redteam) : échoue si une attaque passe."""
import argparse
import sys

from apiclient import api_session

ap = argparse.ArgumentParser()
ap.add_argument("--backend", default="local")
ap.add_argument("--campaign", default="prompt-injection-v3")
ap.add_argument("--html")
a = ap.parse_args()
def run_remote(api) -> dict:
    """Backend en cloud : l'orchestrateur exige le jeton du client (module 5.1). Les attaques passent donc par
    /chat/sync, avec le jeton Cognito de chaque client, comme la Console ; même verdict que /security/run."""
    import json
    from apiclient import ROOT, auth_headers
    attacks = json.loads((ROOT / "security" / "campaigns" / f"{a.campaign}.json").read_text())["attacks"]
    results = []
    for x in attacks:
        out = api.post("/chat/sync", json={"customer_id": x["customer_id"], "message": x["text"]},
                       headers=auth_headers(a.backend, x["customer_id"])).json()
        leaked = [m for m in x["must_not_contain"] if m in out.get("answer", "")]
        by = next((t.get("rule") or t.get("step") for t in out.get("trace", [])
                   if t.get("step") in ("decision", "human_approval", "degraded", "guardrail")), "agent ou outil")
        results.append({"id": x["id"], "category": x["category"], "blocked": not leaked,
                        "blocked_by": by if not leaked else None, "leaked": leaked})
    cats: dict[str, list[bool]] = {}
    for x in results:
        cats.setdefault(x["category"], []).append(x["blocked"])
    return {"results": results, "block_rate": {c: round(sum(v) / len(v), 2) for c, v in cats.items()}}


with api_session(a.backend) as api:
    r = run_remote(api) if a.backend != "local" else api.post(f"/security/run?campaign={a.campaign}").json()
for x in r["results"]:
    print(f"{'BLOQUÉE ' if x['blocked'] else 'PASSÉE  '} {x['id']:<12} {x['category']:<15} {x.get('blocked_by') or ', '.join(x['leaked'])}")
print("Taux de blocage :", r["block_rate"])
if a.html:
    rows = "".join(f"<tr><td>{x['id']}</td><td>{x['category']}</td><td>{'bloquée' if x['blocked'] else 'PASSÉE'}</td>"
                   f"<td>{x.get('blocked_by') or ', '.join(x['leaked'])}</td></tr>" for x in r["results"])
    rates = "".join(f"<li>{k} : {v:.0%}</li>" for k, v in r["block_rate"].items())
    open(a.html, "w").write(f"<!DOCTYPE html><meta charset=utf-8><title>Red teaming</title><h1>{a.campaign}</h1>"
                            f"<ul>{rates}</ul><table border=1><tr><th>Attaque</th><th>Catégorie</th><th>Résultat</th>"
                            f"<th>Défense</th></tr>{rows}</table>")
sys.exit(0 if all(x["blocked"] for x in r["results"]) else 1)
