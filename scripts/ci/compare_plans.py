"""Pipeline d'infrastructure (module 15.3) : le plan recalculé sur main doit faire exactement ce que la PR a montré.

Entre la relecture et la fusion, le state a pu bouger (un déploiement applicatif, par exemple) : le plan enregistré sur
la pull request devient alors « stale » et Terraform refuse de l'appliquer. On recalcule donc le plan sur main, et on
ne l'applique que si ses changements (adresse et action de chaque ressource) sont identiques à ceux du plan relu.
    python3 compare_plans.py plan-relu.json plan-main.json   → 0 identique · 1 différent · 3 rien à appliquer
"""
import json
import sys


def changes(path: str) -> set[tuple[str, str]]:
    plan = json.load(open(path))
    return {(r["address"], "/".join(r["change"]["actions"])) for r in plan.get("resource_changes", [])
            if r["change"]["actions"] not in (["no-op"], ["read"])}


reviewed, current = changes(sys.argv[1]), changes(sys.argv[2])
for address, action in sorted(current):
    print(f"  {action:<16} {address}")
if reviewed != current:
    for address, action in sorted(reviewed - current):
        print(f"  relu, absent sur main : {action} {address}")
    for address, action in sorted(current - reviewed):
        print(f"  sur main, jamais relu : {action} {address}")
    print("Le plan de main diffère du plan relu : rien n'est appliqué. Ouvre une PR pour faire relire ce changement.")
    sys.exit(1)
if not current:
    print("Plan relu sans changement : rien à appliquer")
    sys.exit(3)
print(f"Plan de main identique au plan relu : {len(current)} changement(s) à appliquer")
