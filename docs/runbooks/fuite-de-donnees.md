# Runbook — Fuite de données personnelles

**Déclencheur** : alerte « réponse contenant les données d'un autre client » (détecteur PII de sortie, Grafana), signalement client ou conseiller.
**Gravité** : SEV1. **Responsable** : astreinte support + DPO.

## 1. Contenir (objectif : 15 minutes)
1. Console ShopAssist → **Admin** → désactiver l'agent concerné (bouton d'arrêt). Le mode dégradé prend le relais.
2. Si la cause est un outil MCP : retirer la cible de la passerelle (AgentCore Gateway, Toolbox Foundry ou Agent Gateway).
3. Noter l'heure de début et l'heure de confinement.

## 2. Mesurer
1. `make incident-sessions FROM=HH:MM TO=HH:MM` : liste des sessions concernées.
2. Ouvrir 2 ou 3 traces pour identifier la cause (garde-fou contourné, identité non propagée, outil sans filtre).
3. Lister les clients dont les données ont été exposées, et ceux qui les ont reçues.

## 3. Notifier
- DPO immédiatement. Le RGPD impose une notification à l'autorité sous 72 heures si le risque est avéré.
- Clients concernés : modèle de message validé par le juridique.

## 4. Corriger et vérifier
1. Corriger, ajouter le cas au jeu de régression (`make eval-add-from-trace`), faire passer le pipeline.
2. Réactiver l'agent en canary (`make canary ... PERCENT=10`), surveiller 1 heure, puis 100 %.

## 5. Post-mortem (sous 5 jours ouvrés)
Chronologie, cause racine, ce qui a bien marché, actions avec propriétaire et date. Sans recherche de coupable.
