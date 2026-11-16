# Projet AgentCore CLI (module 4)

Créé avec la nouvelle CLI AgentCore (`npm install -g @aws/agentcore`), qui génère un projet CDK :

```bash
cd infra/aws-agents
agentcore create --name shopassist --defaults        # une seule fois, déjà fait dans ce dépôt
agentcore dev                                        # exécution locale
agentcore deploy                                     # synthèse CDK + déploiement des runtimes
agentcore invoke --runtime orchestrator '{"customer_id":"C001","question":"Où en est ma commande ?"}'
agentcore logs --runtime orchestrator --follow
```

`agentcore.json` déclare trois runtimes construits depuis les Dockerfiles du dépôt : l'orchestrateur (protocole HTTP),
l'agent Commandes (protocole A2A) et le serveur MCP Commandes (protocole MCP). Le reste (passerelle, mémoire,
Code Interpreter, garde-fous) est créé dans la console au module 4, puis par Terraform au module 5.

Les noms de champs de `agentcore.json` suivent la version de la CLI figée dans `versions.md` ;
`agentcore validate` signale tout écart après une mise à jour.
