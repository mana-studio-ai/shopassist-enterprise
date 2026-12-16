# Défi final — l'agent Fidélité (module 18)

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
make test-loyalty
make scenarios                                  # pile locale complète, agent Fidélité compris (ports 8105, 9005)
```

## La correction (AWS)
Regarde-la seulement après avoir essayé.
- `loyalty-agent/` : l'agent A2A et, dans la même image (`LOYALTY_MODE=mcp`), le serveur de ses outils.
- `core/orchestrator` : intention `loyalty`, validation humaine au-delà de 20 € (`interrupt`).
- `infra/modules/aws/loyalty_agent/` : deux runtimes, deux rôles, la cible `loyalty-tools` et les politiques ;
  activé par `enable_loyalty = true` dans `infra/envs/aws`.
- `policies/cedar/loyalty/` : le plafond de 20 € appliqué par la passerelle.
- `evals/datasets/golden.jsonl` (10 cas `fidelite`), `security/campaigns/loyalty-v1.json` (10 attaques).
- `make aws-loyalty-policy-test` : la politique, testée directement sur la passerelle.
