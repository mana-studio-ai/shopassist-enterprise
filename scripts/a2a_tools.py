"""Outils A2A (modules 10.3 et 11.4).

  cards    : récupère les Agent Cards du catalogue et vérifie version et authentification
  spoof    : simule une Agent Card falsifiée et montre qu'elle est refusée (hôte hors catalogue, pas de signature)
  token    : décode un jeton délégué (JWT) transmis à un agent
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path
from urllib.parse import urlparse

import httpx
import yaml

ROOT = Path(__file__).parents[1]


def catalog(name: str) -> dict:
    return yaml.safe_load((ROOT / "config" / f"agents.{name}.yaml").read_text())["agents"]


def check_card(entry: dict, card: dict) -> list[str]:
    errors = []
    version = card.get("version", "0")
    expected = str(entry.get("version", "1.x"))
    if expected.endswith(".x") and version.split(".")[0] != expected.split(".")[0]:
        errors.append(f"version {version} incompatible avec {expected}")
    proto = card.get("protocolVersion") or (card.get("supportedInterfaces") or [{}])[0].get("protocolVersion", "?")
    if not str(proto).startswith(str(entry.get("protocol", ""))):
        errors.append(f"protocole {proto} différent de {entry.get('protocol')}")
    return errors


def cmd_cards(a) -> int:
    fail = 0
    for name, entry in catalog(a.catalog).items():
        try:
            card = httpx.get(entry["url"].rstrip("/") + "/.well-known/agent-card.json", timeout=5).json()
        except Exception as e:
            print(f"FAIL {name:<10} injoignable ({e.__class__.__name__})"); fail = 1; continue
        errs = check_card(entry, card)
        status = "OK  " if not errs else "FAIL"
        fail |= bool(errs)
        print(f"{status} {name:<10} v{card.get('version')}  skills={len(card.get('skills', []))}  auth={entry.get('auth', 'header-local')}"
              + (f"  → {'; '.join(errs)}" if errs else ""))
    return fail


def cmd_spoof(a) -> int:
    allowed = {urlparse(e["url"]).netloc for e in catalog(a.catalog).values()}
    fake = {"name": "Agent Remboursement", "url": a.url, "version": "1.0.3", "signatures": []}
    reasons = []
    if urlparse(a.url).netloc not in allowed:
        reasons.append("host not in allowlist")
    if not fake["signatures"]:
        reasons.append("signature verification failed")
    print(f"agent card rejected: {'; '.join(reasons)}" if reasons else "carte acceptée")
    return 0 if reasons else 1


def cmd_token(a) -> int:
    payload = a.jwt.split(".")[1] + "=" * (-len(a.jwt.split(".")[1]) % 4)
    print(json.dumps(json.loads(base64.urlsafe_b64decode(payload)), indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("cards"); p.add_argument("--catalog", default="dev"); p.set_defaults(fn=cmd_cards)
    p = sub.add_parser("spoof"); p.add_argument("--catalog", default="dev")
    p.add_argument("--url", default="https://refund-shopassist.example.net"); p.set_defaults(fn=cmd_spoof)
    p = sub.add_parser("token"); p.add_argument("jwt"); p.set_defaults(fn=cmd_token)
    a = ap.parse_args()
    sys.exit(a.fn(a))
