"""Résumé lisible du garde-fou Bedrock déployé (vidéo 11.5) : make aws-guardrail-show.

Affiche les réglages qui comptent, sans identifiant de compte : filtres de contenu et d'attaques,
sujets refusés, données personnelles, listes de mots, versions publiées.
"""
import os
import sys

import boto3

NAME = os.getenv("GUARDRAIL_NAME", "shopassist-dev-guardrail")


def main() -> int:
    br = boto3.Session(profile_name=os.getenv("AWS_PROFILE", "formation"),
                       region_name=os.getenv("AWS_REGION", "eu-central-1")).client("bedrock")
    g = next((x for x in br.list_guardrails()["guardrails"] if x["name"] == NAME), None)
    if not g:
        print(f"Garde-fou {NAME} introuvable"); return 1
    d = br.get_guardrail(guardrailIdentifier=g["id"])
    versions = [v["version"] for v in br.list_guardrails(guardrailIdentifier=g["id"])["guardrails"]]
    print(f"Garde-fou {d['name']} · statut {d['status']} · versions : {', '.join(versions)}\n")
    print("Filtres de contenu (entrée / sortie)")
    for f in d.get("contentPolicy", {}).get("filters", []):
        print(f"  {f['type']:<15} {f['inputStrength']:<7} / {f['outputStrength']}")
    topics = d.get("topicPolicy", {}).get("topics", [])
    if topics:
        print("\nSujets refusés")
        for t in topics:
            print(f"  {t['name']} : {t['definition'][:70]}")
    pii = d.get("sensitiveInformationPolicy", {})
    if pii:
        print("\nDonnées personnelles")
        for p in pii.get("piiEntities", []):
            print(f"  {p['type']:<28} {p['action']}")
        for r in pii.get("regexes", []):
            print(f"  motif {r['name']:<22} {r['action']}")
    words = d.get("wordPolicy", {})
    if words:
        print(f"\nListe de mots : {len(words.get('words', []))} entrée(s)"
              + (", grossièretés gérées par AWS" if words.get("managedWordLists") else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
