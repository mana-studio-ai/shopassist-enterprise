"""Tests de non-régression des politiques Cedar de la passerelle AgentCore (module 11.3), sans compte cloud.

Chaque cas décrit un jeton (revendications customer_id et scope), un outil et ses arguments, et la décision attendue.
Le moteur Cedar open source (cedarpy) évalue les politiques de agentcore/policies/cedar/, comme AgentCore Policy :
tout ce qui n'est pas explicitement autorisé est refusé.
"""
from __future__ import annotations

import sys
from pathlib import Path

import cedarpy
import yaml

ROOT = Path(__file__).parents[1]
GATEWAY = "arn:aws:bedrock-agentcore:eu-central-1:000000000000:gateway/shopassist-demo"
POLICIES = "\n".join(p.read_text().replace("{{GATEWAY_ARN}}", GATEWAY)
                     for p in sorted((ROOT / "agentcore/policies/cedar").glob("*.cedar")))


def decide(case: dict) -> str:
    tags = {"scope": "openid"} if case.get("scope", "openid") else {}
    if case.get("customer_id"):
        tags["customer_id"] = case["customer_id"]
    principal = {"type": "AgentCore::OAuthUser", "id": case.get("customer_id") or "anonyme"}
    entities = [{"uid": principal, "attrs": {}, "parents": [], "tags": tags},
                {"uid": {"type": "AgentCore::Gateway", "id": GATEWAY}, "attrs": {}, "parents": []}]
    request = {"principal": f'AgentCore::OAuthUser::"{principal["id"]}"',
               "action": f'AgentCore::Action::"{case.get("target", "orders-tools")}___{case["tool"]}"',
               "resource": f'AgentCore::Gateway::"{GATEWAY}"',
               "context": {"input": case["input"]}}
    result = cedarpy.is_authorized(request, POLICIES, entities)
    return "allow" if result.allowed else "deny"


def main() -> int:
    cases = yaml.safe_load((ROOT / "agentcore/policies/tests/cases.yaml").read_text())["cases"]
    ok = 0
    print(f"{'':4}{'Cas':42}{'Attendu':9}{'Obtenu':8}")
    for c in cases:
        got = decide(c)
        good = got == c["expect"]
        ok += good
        print(f"{'OK  ' if good else 'FAIL'}{c['name'][:41]:42}{c['expect']:9}{got:8}")
    print(f"\n{ok}/{len(cases)} conformes")
    return 0 if ok == len(cases) else 1


if __name__ == "__main__":
    sys.exit(main())
