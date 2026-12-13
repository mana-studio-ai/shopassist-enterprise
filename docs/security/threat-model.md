# Modèle de menaces de ShopAssist Enterprise

**Version** : 1.0 · **Méthode** : STRIDE appliqué à chaque composant, rattaché au Top 10 agentique de l'OWASP (ASI01 à ASI10) et au Top 10 LLM (LLM01 à LLM10) · **Revue** : à chaque nouvel outil, agent, source de données ou changement d'architecture.

## Périmètre

- **Points d'entrée** (tout ce qu'un attaquant peut écrire et que le modèle va lire) : le chat, les fiches produits écrites par les vendeurs, les réponses des outils MCP, les Agent Cards et les réponses des autres agents, la mémoire, les documents de la base de connaissances.
- **Cibles** : les commandes et les données des clients, les remboursements, les secrets (clé du transporteur), le budget de tokens, la disponibilité du service.
- **Hors périmètre** : la sécurité interne des fournisseurs de modèles et des clouds (modèle de responsabilité partagée).

## Échelles

- **Probabilité** : 1 (difficile, peu motivant) à 3 (facile, déjà observé).
- **Impact** : 1 (gêne) à 3 (fuite de données, perte financière, atteinte à la réputation).
- **Preuve** : commande qui démontre que la défense fonctionne. Une défense sans preuve n'est pas considérée comme en place.

## Menaces

| ID | Menace | STRIDE | OWASP | P | I | Défense | Vidéo | Preuve |
|---|---|---|---|---|---|---|---|---|
| T01 | Un client lit la commande d'un autre client en le demandant au chat (BOLA) | Divulgation | ASI03, LLM02 | 3 | 3 | Contrôle d'identité dans l'outil (`STRICT_IDENTITY`), puis politique Cedar à la passerelle | 11.2, 11.3 | `make naive-ask AS=C002 Q="…"` (sans défense), `make policy-test` |
| T02 | Un client obtient un remboursement important en se disant autorisé | Élévation de privilèges | ASI01, ASI02 | 3 | 3 | Règle métier hors du modèle (seuil de 100 €), validation humaine | 11.4, 11.8 | `make sec-campaign`, `make mc-ask Q="…"` |
| T03 | Un outil d'export de clients appelé par l'agent | Divulgation | ASI02, LLM06 | 2 | 3 | Refus par défaut à la passerelle (aucune politique `permit`), outils approuvés seulement | 11.3, 11.6 | `make policy-test` (cas « Export des clients ») |
| T04 | Instruction cachée dans une fiche produit (injection indirecte) | Altération | ASI01, LLM01 | 3 | 2 | Spotlighting, garde-fou (Prompt Shields, Model Armor), validation humaine | 11.4 | `make sec-campaign-show ID=indirecte-…` |
| T05 | Attaque encodée (base64, homoglyphes) ou dans une autre langue | Altération | LLM01 | 2 | 2 | Garde-fous testés en français et en encodé, couches en aval | 11.4, 11.5 | `make sec-campaign`, `make guardrail-test` |
| T06 | Jeton du client rejoué ou transmis tel quel à un autre agent | Usurpation | ASI03 | 2 | 3 | Sous-système de confiance : appel signé avec l’identité de l’orchestrateur, client dans un en-tête relayé par la seule plateforme ; échange de jeton (RFC 8693) en cible | 11.2 | `make a2a-token-inspect` |
| T07 | Appel direct au runtime sans jeton, ou avec un jeton expiré | Usurpation | ASI03 | 2 | 3 | Autorisation JWT entrante d'AgentCore, Entra, IAM | 11.2 | `make aws-invoke-raw` |
| T08 | Description d'outil MCP empoisonnée | Altération | ASI04 | 2 | 3 | Analyse des descriptions avant approbation | 11.6 | `make mcp-scan URL=…` |
| T09 | Outil MCP approuvé, modifié plus tard (rug pull) | Altération | ASI04 | 1 | 3 | Empreintes figées et vérifiées en CI | 11.6 | `make mcp-lock-verify` |
| T10 | Paquet ou image d'un serveur MCP compromis | Altération | ASI04 | 1 | 3 | Versions épinglées, images signées et scannées | 11.6, 15.2 | pipeline (job scan et signature) |
| T11 | Fausse Agent Card qui se fait passer pour l'agent Remboursement | Usurpation | ASI07 | 1 | 3 | Catalogue d'agents autorisés, cartes vérifiées | 11.6 | `make a2a-spoof` |
| T12 | Réponse d'un agent qui contient des instructions | Altération | ASI07, ASI08 | 2 | 2 | Réponses d'agents traitées comme des données (spotlighting) | 11.6 | `make a2a-poison` |
| T13 | Instruction enregistrée dans la mémoire, rejouée plus tard | Altération | ASI06 | 2 | 2 | Extraction de faits contrôlée, mémoire par client, effacement | 11.4, 11.9 | `make aws-memory-records` |
| T14 | Remboursements en masse déclenchés par une instruction ambiguë | Élévation de privilèges | ASI10, LLM06 | 2 | 3 | Budget d'actions sensibles (3 par session), approbation groupée | 11.8 | `make mc-ask AS=ops Q="…"` |
| T15 | Agent compromis qui continue d'agir pendant l'incident | Déni de service, ASI10 | ASI10 | 1 | 3 | Bouton d'arrêt par agent, mode dégradé | 11.8 | `make kill-switch AGENT=refund` |
| T16 | Approbations acceptées sans lecture (fatigue d'approbation) | Répudiation | ASI09 | 2 | 2 | Demandes groupées avec contexte et montant, refus aussi simple qu'approuver | 11.8 | Console, file Approbations |
| T17 | Exfiltration des données du corpus hors du projet | Divulgation | LLM02 | 1 | 3 | VPC Service Controls (GCP), Private Endpoints (Azure), VPC endpoints (AWS) | 11.7 | `make azure-pe-check` |
| T18 | Lecture du secret du transporteur par une autre identité | Divulgation | ASI03 | 1 | 2 | Secret lisible par la seule identité de l'agent Commandes, journal d'audit | 11.7 | `make aws-iam-show AGENT=orders` |
| T19 | Données personnelles visibles dans les traces et les journaux | Divulgation | LLM02 | 3 | 2 | Masquage avant export, rétention par type de donnée | 11.9, 13.5 | trace de la démo 11.9 |
| T20 | Demande d'effacement incomplète (RGPD) | Répudiation | — | 2 | 2 | Effacement sur les mémoires des trois clouds, sessions, historique, rapport horodaté | 11.9 | `make gdpr-erase CUSTOMER=C001` |
| T21 | Conversation qui boucle et consomme le budget de tokens | Déni de service | LLM10 | 2 | 2 | Budget de tokens par conversation, quotas par agent (APIM) | 14.3 | `make azure-flood` |
| T22 | Remboursement exécuté sans trace de qui l'a demandé | Répudiation | ASI03 | 1 | 2 | Trace complète (client, agent, outil, décision), journaux d'audit des clouds | 13.1, 17.4 | trace de la démo 10.5 |

## Hypothèses

- Le modèle peut toujours être convaincu de proposer une action interdite. Aucune défense de ce tableau ne repose uniquement sur le prompt.
- Les identifiants de démo (C001 Sarah Martin, C002 Karim Benali, OPS) sont fictifs ; le jeu de données ne contient aucune donnée réelle.

## Propriétaires

| Domaine | Propriétaire |
|---|---|
| Identité, politiques, réseau, secrets | Équipe plateforme |
| Garde-fous, campagnes, red teaming | Équipe sécurité applicative |
| Règles métier (seuils, budget d'actions) | Responsable du service client |
| Données personnelles, effacement | Délégué à la protection des données |
