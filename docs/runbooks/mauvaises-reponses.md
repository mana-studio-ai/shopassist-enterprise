# Runbook — Hausse des mauvaises réponses

**Déclencheur** : score d'évaluation en ligne en baisse de plus de 10 % sur 1 heure, ou pouces vers le bas > 15 %.
**Gravité** : SEV3 (SEV2 si une règle métier est violée, par exemple un remboursement validé au-delà du seuil).

## 1. Qualifier
1. Grafana → « Canary : score d'évaluation en ligne par version » : la baisse suit-elle un déploiement ?
2. Console → onglet **Évals** → avis négatifs récents : quel agent, quelle intention ?
3. Ouvrir 5 traces : routage faux, document manquant dans la base de connaissances, outil en erreur, ou modèle changé.

## 2. Agir
- Après un déploiement : `make rollback AGENT=... CLOUD=...` (retour à 100 % sur la version stable).
- Base de connaissances : réindexer, vérifier la date des documents.
- Règle métier violée : désactiver l'agent, traiter comme un incident SEV2.

## 3. Ne pas oublier
Chaque mauvaise réponse confirmée devient un cas de régression : `make eval-add-from-trace TRACE=...`.
