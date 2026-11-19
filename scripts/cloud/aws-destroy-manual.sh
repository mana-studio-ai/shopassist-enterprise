#!/usr/bin/env bash
# Détruit la version manuelle AWS (module 4.11) : pile du CLI AgentCore, puis ressources créées dans la console.
set -uo pipefail
REGION="${AWS_REGION:-eu-central-1}"
echo "→ Piles CloudFormation créées par le CLI AgentCore (AgentCore-shopassist-<cible>)"
for s in $(aws cloudformation list-stacks --region "$REGION" \
             --stack-status-filter CREATE_COMPLETE UPDATE_COMPLETE UPDATE_ROLLBACK_COMPLETE ROLLBACK_COMPLETE \
             --query "StackSummaries[?starts_with(StackName,'AgentCore-shopassist')].StackName" --output text); do
  # Les journaux de construction des images sont conservés par la pile (Retain) : on les note avant de la supprimer.
  logs=$(aws cloudformation list-stack-resources --stack-name "$s" --region "$REGION" \
           --query "StackResourceSummaries[?ResourceType=='AWS::Logs::LogGroup'].PhysicalResourceId" --output text)
  aws cloudformation delete-stack --stack-name "$s" --region "$REGION" && echo "  pile $s : suppression lancée (runtimes, ECR, CodeBuild, rôles)"
  aws cloudformation wait stack-delete-complete --stack-name "$s" --region "$REGION" && echo "  pile $s : supprimée"
  for g in $logs; do aws logs delete-log-group --log-group-name "$g" --region "$REGION" 2>/dev/null && echo "  journaux $g"; done
done
for g in $(aws logs describe-log-groups --region "$REGION" --log-group-name-prefix /aws/bedrock-agentcore/runtimes/shopassist_ \
             --query "logGroups[].logGroupName" --output text); do
  aws logs delete-log-group --log-group-name "$g" --region "$REGION" && echo "  journaux $g"; done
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
# --- Ressources créées en ligne de commande (méthode hybride, vidéos 4.6 à 4.10), relues dans .aws-manual.env ---
STATE="$(dirname "$0")/../../.aws-manual.env"
val() { [ -f "$STATE" ] && sed -n "s/^$1=//p" "$STATE" | head -1; }
echo "→ Passerelle (4.6) : identifiants, annuaire Cognito, API transporteur de démonstration"
aws bedrock-agentcore-control delete-api-key-credential-provider --name carrier-api-key --region "$REGION" >/dev/null 2>&1 \
  && echo "  fournisseur d'identifiants carrier-api-key"
pool=$(val COGNITO_USER_POOL_ID); domain=$(val COGNITO_DOMAIN)
if [ -n "$pool" ]; then
  [ -n "$domain" ] && aws cognito-idp delete-user-pool-domain --domain "$domain" --user-pool-id "$pool" --region "$REGION" >/dev/null 2>&1
  aws cognito-idp delete-user-pool --user-pool-id "$pool" --region "$REGION" && echo "  annuaire Cognito shopassist-customers"
fi
aws secretsmanager delete-secret --secret-id shopassist/gateway-agents-client --force-delete-without-recovery \
  --region "$REGION" >/dev/null 2>&1 && echo "  secret shopassist/gateway-agents-client"
aws lambda delete-function --function-name shopassist-carrier-mock --region "$REGION" 2>/dev/null && echo "  Lambda shopassist-carrier-mock"
echo "→ API sur ECS Express (4.9)"
svc=$(val API_SERVICE_ARN)
[ -n "$svc" ] && aws ecs delete-express-gateway-service --service-arn "$svc" --region "$REGION" >/dev/null 2>&1 \
  && echo "  service ECS Express shopassist-api (et son équilibreur de charge)"
echo "→ Console sur S3 + CloudFront (4.10)"
dist=$(val FRONT_DISTRIBUTION_ID); bucket=$(val FRONT_BUCKET)
if [ -n "$dist" ]; then
  etag=$(aws cloudfront get-distribution-config --id "$dist" --query ETag --output text)
  if [ "$(aws cloudfront get-distribution-config --id "$dist" --query DistributionConfig.Enabled --output text)" = True ]; then
    aws cloudfront get-distribution-config --id "$dist" --query DistributionConfig --output json \
      | python3 -c "import json,sys; c=json.load(sys.stdin); c['Enabled']=False; print(json.dumps(c))" > /tmp/shopassist-cf.json
    aws cloudfront update-distribution --id "$dist" --if-match "$etag" --distribution-config file:///tmp/shopassist-cf.json >/dev/null
    rm -f /tmp/shopassist-cf.json; echo "  distribution CloudFront : désactivation (15 min environ)"
  fi
  aws cloudfront wait distribution-deployed --id "$dist" && \
    aws cloudfront delete-distribution --id "$dist" --if-match "$(aws cloudfront get-distribution-config --id "$dist" --query ETag --output text)" \
    && echo "  distribution CloudFront supprimée"
fi
for oac in $(aws cloudfront list-origin-access-controls --query "OriginAccessControlList.Items[?Name=='shopassist-console-oac'].Id" --output text); do
  aws cloudfront delete-origin-access-control --id "$oac" --if-match "$(aws cloudfront get-origin-access-control --id "$oac" --query ETag --output text)" \
    2>/dev/null && echo "  contrôle d'accès à l'origine shopassist-console-oac"; done
[ -n "$bucket" ] && aws s3 rb "s3://$bucket" --force --region "$REGION" >/dev/null 2>&1 && echo "  bucket $bucket"
for role in shopassist-gateway-role shopassist-carrier-mock-role shopassist-api-execution shopassist-api-task \
            shopassist-api-infrastructure; do
  aws iam get-role --role-name "$role" >/dev/null 2>&1 || continue
  for p in $(aws iam list-role-policies --role-name "$role" --query PolicyNames --output text); do
    aws iam delete-role-policy --role-name "$role" --policy-name "$p"; done
  for p in $(aws iam list-attached-role-policies --role-name "$role" --query "AttachedPolicies[].PolicyArn" --output text); do
    aws iam detach-role-policy --role-name "$role" --policy-arn "$p"; done
  aws iam delete-role --role-name "$role" && echo "  rôle IAM $role"
done
[ -f "$STATE" ] && rm -f "$STATE" && echo "  fichier d'état .aws-manual.env"
echo "Terminé. Vérifier la distribution CloudFront (désactivation puis suppression : 15 min)."
