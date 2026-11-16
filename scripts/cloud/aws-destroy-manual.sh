#!/usr/bin/env bash
# Détruit la version manuelle AWS (module 4.11) : pile du CLI AgentCore, puis ressources créées dans la console.
set -uo pipefail
REGION="${AWS_REGION:-eu-central-1}"
echo "→ Piles CloudFormation créées par le CLI AgentCore"
for s in $(aws cloudformation list-stacks --region "$REGION" --stack-status-filter CREATE_COMPLETE UPDATE_COMPLETE \
             --query "StackSummaries[?starts_with(StackName,'AgentCore-shopassist')].StackName" --output text); do
  aws cloudformation delete-stack --stack-name "$s" --region "$REGION" && echo "  pile $s : suppression lancée"
done
echo "→ Ressources créées dans la console (liste de noms du module 4)"
for id in $(aws bedrock-agentcore-control list-memories --region "$REGION" --query "memories[?starts_with(id,'shopassist_memory')].id" --output text); do
  aws bedrock-agentcore-control delete-memory --memory-id "$id" --region "$REGION" >/dev/null && echo "  mémoire $id"; done
for id in $(aws bedrock-agentcore-control list-gateways --region "$REGION" --query "items[?name=='shopassist-gateway'].gatewayId" --output text); do
  for t in $(aws bedrock-agentcore-control list-gateway-targets --gateway-identifier "$id" --region "$REGION" --query "items[].targetId" --output text); do
    aws bedrock-agentcore-control delete-gateway-target --gateway-identifier "$id" --target-id "$t" --region "$REGION" >/dev/null; done
  aws bedrock-agentcore-control delete-gateway --gateway-identifier "$id" --region "$REGION" >/dev/null && echo "  passerelle $id"; done
for id in $(aws bedrock-agentcore-control list-code-interpreters --region "$REGION" --query "codeInterpreterSummaries[?name=='shopassist_analyst'].codeInterpreterId" --output text); do
  aws bedrock-agentcore-control delete-code-interpreter --code-interpreter-id "$id" --region "$REGION" >/dev/null && echo "  code interpreter $id"; done
for id in $(aws bedrock list-guardrails --region "$REGION" --query "guardrails[?name=='shopassist-guardrail'].id" --output text); do
  aws bedrock delete-guardrail --guardrail-identifier "$id" --region "$REGION" && echo "  garde-fou $id"; done
for id in $(aws bedrock-agent list-knowledge-bases --region "$REGION" --query "knowledgeBaseSummaries[?name=='shopassist-kb'].knowledgeBaseId" --output text); do
  aws bedrock-agent delete-knowledge-base --knowledge-base-id "$id" --region "$REGION" >/dev/null && echo "  base de connaissances $id"; done
for r in shopassist-api shopassist-orchestrator shopassist-orders shopassist-mcp-orders; do
  aws ecr delete-repository --repository-name "$r" --force --region "$REGION" >/dev/null 2>&1 && echo "  dépôt ECR $r"; done
echo "Terminé. Vérifier la distribution CloudFront (désactivation puis suppression : 15 min)."
