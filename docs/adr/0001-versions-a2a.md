# ADR 0001 — Versions du protocole A2A entre les agents

**Statut** : accepté — 16/11/2026

## Contexte
Les SDK natifs n'embarquent pas la même version d'A2A :

| Composant | SDK | `a2a-sdk` | Protocole exposé |
|---|---|---|---|
| Agent Commandes | Strands Agents 1.65 | 0.3.26 | A2A 0.3 |
| Agent Remboursement | Agent Framework (`agent-framework-a2a` 1.0.0b261112) | 1.3.0 | A2A 1.0 |
| Agent Connaissance | Google ADK 2.14 | 1.3.0 | A2A 1.0 |
| Orchestrateur | LangGraph + `a2a-sdk` | 1.3.0 | client A2A 1.0 |

## Décision
- Chaque composant garde la version imposée par son SDK, dans son propre environnement et son propre conteneur.
- L'orchestrateur utilise `a2a-sdk` 1.3, dont le client lit le champ `protocolVersion` de l'Agent Card et utilise automatiquement la couche de compatibilité `a2a.compat.v0_3` pour les agents en 0.3.
- Le catalogue de l'orchestrateur (`config/agents.*.yaml`) indique la version de protocole attendue pour chaque agent.

## Vérification
Test d'interopérabilité : serveur A2A 0.3 (`a2a-sdk` 0.3.26) appelé par `create_client()` de `a2a-sdk` 1.3 → réponse reçue, transport de compatibilité sélectionné automatiquement. Le test automatisé est dans `tests/interop/`.

## Conséquences
- Quand Strands passera à A2A 1.0, seule la version attendue dans le catalogue change.
- Exemple concret pour la vidéo 10.3 (versions des Agent Cards) : un même orchestrateur parle à des agents de versions différentes.
