# ADR 0002 — L'API embarque l'orchestrateur en local, l'appelle à distance en cloud

**Statut** : accepté.

## Contexte
L'orchestrateur LangGraph est déployé comme un agent à part entière (AgentCore Runtime, hosted agent Foundry, Agent Runtime).
En local et dans les tests, démarrer un service de plus ralentit tout et n'apporte rien.

## Décision
- Sans `ORCHESTRATOR_URL`, l'API importe le graphe et l'exécute dans son processus (tests, pile locale, CI).
- Avec `ORCHESTRATOR_URL`, l'API utilise `RemoteOrchestrator`, qui appelle le contrat HTTP de l'orchestrateur
  (`POST /invocations`, `GET /ping`) et reconstruit la même structure de résultat, interruptions comprises.
- Les deux chemins sont couverts par les tests (`test_orchestrateur_distant`).

## Conséquences
- Le bouton d'arrêt de l'onglet **Admin** agit sur le catalogue de l'orchestrateur embarqué. En cloud, il passe par
  le catalogue de l'orchestrateur déployé (variable `AGENTS_CATALOG`, rechargé à chaque appel).
- L'approbation humaine fonctionne dans les deux modes : l'état du graphe est gardé côté orchestrateur (checkpointer),
  l'API ne garde que la liste des demandes en attente.
