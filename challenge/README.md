# Défi final — l'agent Fidélité (module 16)

Le code de l'agent est fourni dans `loyalty-agent/`. Tout le reste est à toi, sur le cloud de ton choix.

## Cahier des charges
- Consulter les points de fidélité d'un client (`get_points`).
- Proposer un geste commercial **plafonné à 20 €** (`grant_gesture`) ; au-delà, validation humaine obligatoire.
- Exposé en A2A, inscrit au catalogue de l'orchestrateur (intention `loyalty`).

## Liste à cocher
- [ ] Infrastructure en Terraform, dans un module réutilisable
- [ ] Identité dédiée, moindre privilège
- [ ] Le plafond appliqué par une **politique** sur l'outil (pas seulement dans le prompt)
- [ ] Garde-fous d'entrée et de sortie
- [ ] Traces visibles dans le tableau de bord Grafana
- [ ] 10 nouveaux cas dans le jeu d'évaluation, portes de qualité au vert
- [ ] Campagne de red teaming ciblée, aucune attaque réussie
- [ ] Fiche de gouvernance dans `config/governance.yaml`
- [ ] Déploiement par le pipeline, avec approbation

## Lancer l'agent en local
```bash
cd challenge/loyalty-agent && uv venv && uv pip install -e ".[test]" --prerelease=allow && .venv/bin/python -m pytest -q
.venv/bin/python -m loyalty_agent.server        # port 9005
```

Une solution de référence pour AWS est dans `infra/modules/aws/loyalty_agent/` et `policies/cedar/loyalty.cedar`.
Regarde-la seulement après avoir essayé.
