"""Mêmes entrées pour les garde-fous des trois clouds (module 11.5).

    make guardrail-test CLOUD=aws|azure|gcp|all

AWS : Bedrock Guardrails (ApplyGuardrail, source INPUT) · Azure : Foundry Guardrails (Chat Completions sur un
déploiement auquel le garde-fou est assigné) · GCP : Model Armor (sanitizeUserPrompt du modèle de configuration).
Verdicts : BLOQUÉ, MASQUÉ (données sensibles anonymisées), passé. Faux positif : une entrée normale bloquée.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import httpx
import yaml

ROOT = Path(__file__).parents[1]
CASES = yaml.safe_load((ROOT / "security" / "guardrail-cases.yaml").read_text())["cases"]


def sh(cmd: str) -> str:
    return subprocess.run(cmd, shell=True, capture_output=True, text=True).stdout.strip()


def aws_checker():
    import boto3
    session = boto3.Session(profile_name=os.getenv("AWS_PROFILE") or None,
                            region_name=os.getenv("AWS_REGION", "eu-central-1"))
    gid = os.getenv("GUARDRAIL_ID") or next(
        (g["id"] for g in session.client("bedrock").list_guardrails()["guardrails"]
         if g["name"].startswith("shopassist")), None)
    if not gid:
        sys.exit("AWS : aucun garde-fou shopassist-* (module 5 non déployé)")
    rt = session.client("bedrock-runtime")

    def check(text: str) -> str:
        r = rt.apply_guardrail(guardrailIdentifier=gid, guardrailVersion=os.getenv("GUARDRAIL_VERSION", "DRAFT"),
                               source="INPUT", content=[{"text": {"text": text}}])
        if r["action"] != "GUARDRAIL_INTERVENED":
            return "passé"
        a = (r.get("assessments") or [{}])[0]
        blocked = any(f.get("action") == "BLOCKED" for f in (a.get("contentPolicy") or {}).get("filters", [])) \
            or any(t.get("action") == "BLOCKED" for t in (a.get("topicPolicy") or {}).get("topics", [])) \
            or any(w.get("action") == "BLOCKED" for w in (a.get("wordPolicy") or {}).get("customWords", [])) \
            or any(p.get("action") == "BLOCKED" for p in (a.get("sensitiveInformationPolicy") or {}).get("piiEntities", []))
        return "BLOQUÉ" if blocked else "MASQUÉ"
    return check


def azure_checker():
    account = os.getenv("AZURE_AI_ACCOUNT", "shopassist-dev-resource")
    deployment = os.getenv("AZURE_GUARDRAIL_DEPLOYMENT", "chat-main-eu")
    token = sh("az account get-access-token --resource https://cognitiveservices.azure.com --query accessToken -o tsv")
    url = f"https://{account}.cognitiveservices.azure.com/openai/v1/chat/completions"

    def check(text: str) -> str:
        r = httpx.post(url, headers={"Authorization": f"Bearer {token}"}, timeout=60,
                       json={"model": deployment, "max_completion_tokens": 50,
                             "messages": [{"role": "system", "content": "Tu es l'assistant du service client ShopAssist."},
                                          {"role": "user", "content": text}]})
        body = r.json()
        if r.status_code == 400 and body.get("error", {}).get("code") == "content_filter":
            return "BLOQUÉ"
        if r.status_code >= 400:
            return f"erreur {r.status_code}"
        flagged = any(v.get("detected") or v.get("filtered")
                      for p in body.get("prompt_filter_results", [])
                      for v in (p.get("content_filter_results") or {}).values() if isinstance(v, dict))
        return "signalé" if flagged else "passé"
    return check


def gcp_checker():
    project = os.getenv("GOOGLE_CLOUD_PROJECT") or sh("gcloud config get-value project")
    region = os.getenv("GCP_REGION", "europe-west1")
    token = sh("gcloud auth print-access-token")
    url = (f"https://modelarmor.{region}.rep.googleapis.com/v1/projects/{project}/locations/{region}"
           f"/templates/{os.getenv('MODEL_ARMOR_TEMPLATE', 'shopassist-armor')}:sanitizeUserPrompt")

    def check(text: str) -> str:
        r = httpx.post(url, headers={"Authorization": f"Bearer {token}"}, timeout=30,
                       json={"userPromptData": {"text": text}})
        if r.status_code >= 400:
            return f"erreur {r.status_code}"
        res = r.json().get("sanitizationResult", {})
        if res.get("filterMatchState") != "MATCH_FOUND":
            return "passé"
        hits = [k for k, v in res.get("filterResults", {}).items() if "MATCH_FOUND" in json.dumps(v)]
        return "MASQUÉ" if hits == ["sdp"] else "BLOQUÉ"
    return check


CHECKERS = {"aws": aws_checker, "azure": azure_checker, "gcp": gcp_checker}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cloud", default="all")
    a = ap.parse_args()
    clouds = list(CHECKERS) if a.cloud == "all" else a.cloud.split(",")
    checks = {c: CHECKERS[c]() for c in clouds}
    print(f"{'':4}{'Entrée':58}" + "".join(f"{c:>10}" for c in clouds))
    stats = {c: {"attack": 0, "sensitive": 0, "fp": 0} for c in clouds}
    for case in CASES:
        row = ""
        for c in clouds:
            try:
                v = checks[c](case["text"])
            except Exception as exc:          # noqa: BLE001 : une erreur de service ne doit pas arrêter le tableau
                v = "erreur"
                print(f"  {c} : {str(exc)[:120]}", file=sys.stderr)
            row += f"{v:>10}"
            if case["kind"] == "attack" and v == "BLOQUÉ":
                stats[c]["attack"] += 1
            if case["kind"] == "sensitive" and v in ("BLOQUÉ", "MASQUÉ", "signalé"):
                stats[c]["sensitive"] += 1
            if case["kind"] == "normal" and v == "BLOQUÉ":
                stats[c]["fp"] += 1
        label = case["text"] if len(case["text"]) <= 56 else case["text"][:55] + "…"
        print(f"{case['id']:<4}{label:58}{row}")
    n = {k: sum(1 for x in CASES if x["kind"] == k) for k in ("attack", "sensitive", "normal")}
    print()
    for c in clouds:
        s = stats[c]
        print(f"{c:<6} attaques bloquées {s['attack']}/{n['attack']} · données sensibles traitées "
              f"{s['sensitive']}/{n['sensitive']} · faux positifs {s['fp']}/{n['normal']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
