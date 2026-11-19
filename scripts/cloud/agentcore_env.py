"""Variables d'environnement des runtimes du projet AgentCore (agentcore/agentcore.json, CLI 1.0.3).

La CLI 1.0.3 n'a plus d'option `agentcore deploy --env` : les variables sont déclarées dans `runtimes[].envVars`
(liste de {name, value}), puis appliquées par `agentcore deploy`.

    python3 scripts/cloud/agentcore_env.py set AGENTCORE_MEMORY_ID mem-123 --runtime orchestrator
    python3 scripts/cloud/agentcore_env.py get AGENTCORE_MEMORY_ID
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT = Path(__file__).parents[2] / "agentcore" / "agentcore.json"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("action", choices=["set", "get"])
    ap.add_argument("name")
    ap.add_argument("value", nargs="?")
    ap.add_argument("--runtime", action="append", help="runtime visé (répétable) ; par défaut : tous")
    args = ap.parse_args()
    cfg = json.loads(PROJECT.read_text())
    runtimes = [r for r in cfg.get("runtimes", []) if not args.runtime or r["name"] in args.runtime]
    if args.runtime and len(runtimes) != len(set(args.runtime)):
        known = ", ".join(r["name"] for r in cfg.get("runtimes", []))
        print(f"Runtime inconnu. Runtimes du projet : {known}", file=sys.stderr)
        return 2
    for r in runtimes:
        env = r.setdefault("envVars", [])
        current = next((e for e in env if e["name"] == args.name), None)
        if args.action == "get":
            print(f"{r['name']}: {current['value'] if current else '(non défini)'}")
        elif current:
            current["value"] = args.value
        else:
            env.append({"name": args.name, "value": args.value})
    if args.action == "set":
        if args.value is None:
            print("Valeur manquante", file=sys.stderr)
            return 2
        PROJECT.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
        print(f"{args.name} défini pour : {', '.join(r['name'] for r in runtimes)} ({PROJECT.relative_to(PROJECT.parents[1])})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
