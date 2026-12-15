# Cartographie des données personnelles de ShopAssist Enterprise

**Version** : 1.0 · **Usage** : registre des traitements (RGPD, article 30), analyse d'impact, réponse aux demandes d'accès et d'effacement (vidéo 11.9). À relire à chaque nouvelle source de données, nouvel agent ou nouveau cloud.

## Données traitées pour une conversation client

| Donnée | Où | Région | Conservation | Protection | Effacement (`make gdpr-erase`) |
|---|---|---|---|---|---|
| Messages du chat | Modèles (Bedrock, Foundry, Gemini) | UE (`eu-central-1`, `swedencentral`, `europe-west1`) | Non conservés par les fournisseurs (pas d'entraînement) | Garde-fous d'entrée et de sortie | Sans objet |
| Faits mémorisés (préférences, contexte) | AgentCore Memory, Foundry Memory, Memory Bank | UE | 30 jours (expiration automatique) | Accès par l'identité de l'agent uniquement | Oui, par client |
| Historique des conversations et approbations | API ShopAssist | UE | Durée de la session, puis 30 jours | Accès par jeton client ou opérateur | Oui |
| Traces (étapes, arguments et sorties d'outils) | LangSmith, CloudWatch, Application Insights, Cloud Trace | UE | 90 jours | E-mails, téléphones, cartes et IBAN masqués (`pii.py`) | Non nécessaire (masquées) |
| Journaux techniques | CloudWatch Logs, Log Analytics, Cloud Logging | UE | 90 jours | Chiffrés (clé KMS sur AWS) | Rotation automatique |
| Jeux d'évaluation | Dépôt (`evals/`) | — | Durée du projet | Anonymisés avant ajout | Sans objet |

## Points d'attention

- Les copies : exports de traces, sauvegardes, jeux construits à partir de conversations. Chaque nouvelle copie ajoute une ligne à ce tableau.
- Les spans OpenTelemetry exportés par les runtimes ne sont pas encore masqués (module 13.5).
- Le client est informé du traitement par la Console (bandeau, page « En savoir plus ») et peut demander un conseiller humain à tout moment (AI Act, article 50).
