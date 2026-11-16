# Runbook — Panne ou dégradation du modèle principal

**Déclencheur** : taux d'erreur 5xx ou 429 du modèle > 5 % pendant 5 minutes, ou latence p95 > 15 s.
**Gravité** : SEV2 (SEV1 si la bascule échoue).

## 1. Vérifier la bascule automatique
- AWS : profil d'inférence inter-régions `eu.` (bascule entre régions UE intégrée).
- Azure : passerelle APIM, pool de backends avec disjoncteur (déploiement secondaire en Data Zone).
- Google Cloud : modèle de secours configuré dans l'orchestrateur (retry puis petit modèle).
Grafana → panneau « Bascules » : la courbe doit monter quand le principal tombe.

## 2. Si la bascule ne suffit pas
1. Passer l'orchestrateur sur le modèle de secours (variable `*_MODEL_MAIN`, redéploiement).
2. Désactiver l'agent Analyste (consommateur le plus lourd) depuis l'onglet **Admin**.
3. Consulter la page de statut du fournisseur et ouvrir un ticket de support.

## 3. Exercice
`make chaos-model CLOUD=azure MODEL=chat-main-eu`, puis `make chaos-model-restore CLOUD=azure`. À faire une fois par trimestre.
