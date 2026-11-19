"""Destruction de la version manuelle AWS (modules 4 et 5), avant le passage à Terraform (module 5.6).

Le plan est d'abord découvert par des appels de lecture seule (list/describe), puis affiché ligne par ligne :
    DRY_RUN=1 make aws-destroy-manual     # plan seul, rien n'est supprimé
    make aws-destroy-manual               # exécution du plan

Conservés : le bucket du state Terraform (shopassist-tfstate-*), la pile CDKToolkit (amorçage CDK du compte), la
configuration Transaction Search et le groupe aws/spans (réglages du compte, partagés).
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from manual import PREFIX, REGION, STATE, client, load_state, say  # noqa: E402

DRY = os.getenv("DRY_RUN", "") not in ("", "0", "false")
PLAN: list[tuple[str, str, object]] = []          # (catégorie, libellé, action)


def plan(category: str, label: str, action) -> None:
    PLAN.append((category, label, action))


def paginate(fn, key: str, **kw) -> list[dict]:
    out, token = [], None
    while True:
        r = fn(**kw, **({"nextToken": token} if token else {}))
        out += r.get(key, [])
        token = r.get("nextToken")
        if not token:
            return out


def wait_until(condition, what: str, timeout: int = 300) -> None:
    start = time.time()
    while not condition():
        if time.time() - start > timeout:
            say(f"  {what} : attente dépassée ({timeout // 60} min)")
            return
        time.sleep(10)


def wait_gone(get, what: str, timeout: int = 900) -> None:
    start = time.time()
    while time.time() - start < timeout:
        try:
            get()
        except Exception:
            return
        time.sleep(10)
    say(f"  {what} : toujours présent après {timeout // 60} min")


# --- Découverte (lecture seule) ---------------------------------------------------------------------
def discover_agentcore(state: dict) -> None:
    ctl = client("bedrock-agentcore-control")
    gateways = [g for g in paginate(ctl.list_gateways, "items") if g["name"].startswith(PREFIX)]
    for g in gateways:
        gw = ctl.get_gateway(gatewayIdentifier=g["gatewayId"])
        if gw.get("policyEngineConfiguration"):
            def detach(gw=gw):
                keys = ("description", "protocolConfiguration", "authorizerConfiguration", "kmsKeyArn",
                        "interceptorConfigurations", "exceptionLevel")
                ctl.update_gateway(gatewayIdentifier=gw["gatewayId"], name=gw["name"], roleArn=gw["roleArn"],
                                   protocolType=gw["protocolType"], authorizerType=gw["authorizerType"],
                                   **{k: gw[k] for k in keys if gw.get(k)})
                time.sleep(15)
            plan("Policy", f"moteur détaché de la passerelle {gw['name']}", detach)
    for e in [e for e in paginate(ctl.list_policy_engines, "policyEngines") if e["name"].startswith(PREFIX)]:
        eid = e["policyEngineId"]
        for p in paginate(ctl.list_policies, "policies", policyEngineId=eid):
            plan("Policy", f"politique {p['name']}",
                 lambda eid=eid, pid=p["policyId"]: ctl.delete_policy(policyEngineId=eid, policyId=pid))

        def delete_engine(eid=eid):
            wait_until(lambda: not paginate(ctl.list_policies, "policies", policyEngineId=eid), "suppression des politiques")
            ctl.delete_policy_engine(policyEngineId=eid)
        plan("Policy", f"moteur de politiques {e['name']}", delete_engine)
    for c in paginate(ctl.list_online_evaluation_configs, "onlineEvaluationConfigs"):
        if c["onlineEvaluationConfigName"].startswith(PREFIX):
            plan("Évaluations", f"évaluation en ligne {c['onlineEvaluationConfigName']}",
                 lambda cid=c["onlineEvaluationConfigId"]: ctl.delete_online_evaluation_config(onlineEvaluationConfigId=cid))
    for g in gateways:
        gid = g["gatewayId"]
        targets = paginate(ctl.list_gateway_targets, "items", gatewayIdentifier=gid)

        def delete_gateway(gid=gid, targets=targets):
            for t in targets:
                ctl.delete_gateway_target(gatewayIdentifier=gid, targetId=t["targetId"])
            wait_until(lambda: not paginate(ctl.list_gateway_targets, "items", gatewayIdentifier=gid), "suppression des cibles")
            ctl.delete_gateway(gatewayIdentifier=gid)
        names = ", ".join(t["name"] for t in targets)
        plan("Passerelle", f"passerelle {g['name']}" + (f" et ses cibles ({names})" if names else ""), delete_gateway)
    for p in ctl.list_api_key_credential_providers().get("credentialProviders", []):
        if p["name"] in ("carrier-api-key",) or p["name"].startswith(PREFIX):
            plan("Passerelle", f"fournisseur d'identifiants {p['name']} (et son secret)",
                 lambda n=p["name"]: ctl.delete_api_key_credential_provider(name=n))
    for m in paginate(ctl.list_memories, "memories"):
        if m["id"].startswith(f"{PREFIX}_"):
            plan("Mémoire", f"mémoire {m['id'].rsplit('-', 1)[0]}", lambda mid=m["id"]: ctl.delete_memory(memoryId=mid))
    for ci in paginate(ctl.list_code_interpreters, "codeInterpreterSummaries"):
        if ci.get("name", "").startswith(PREFIX):
            plan("Code Interpreter", f"code interpreter {ci['name']}",
                 lambda cid=ci["codeInterpreterId"]: ctl.delete_code_interpreter(codeInterpreterId=cid))


def discover_stacks() -> None:
    cfn = client("cloudformation")
    stacks = [s for s in paginate(cfn.list_stacks, "StackSummaries", StackStatusFilter=[
        "CREATE_COMPLETE", "UPDATE_COMPLETE", "UPDATE_ROLLBACK_COMPLETE", "ROLLBACK_COMPLETE"])
              if s["StackName"].startswith("AgentCore-shopassist")]
    for s in stacks:
        def delete(name=s["StackName"]):
            cfn.delete_stack(StackName=name)
            cfn.get_waiter("stack_delete_complete").wait(StackName=name, WaiterConfig={"Delay": 15, "MaxAttempts": 120})
        plan("Runtimes", f"pile {s['StackName']} (6 runtimes, rôles, Lambda, CodeBuild)", delete)


def discover_bedrock() -> None:
    bedrock, agent = client("bedrock"), client("bedrock-agent")
    for g in bedrock.list_guardrails().get("guardrails", []):
        if g["name"].startswith(PREFIX):
            plan("Bedrock", f"garde-fou {g['name']}", lambda gid=g["id"]: bedrock.delete_guardrail(guardrailIdentifier=gid))
    for kb in agent.list_knowledge_bases().get("knowledgeBaseSummaries", []):
        if kb["name"].startswith(PREFIX):
            kid = kb["knowledgeBaseId"]

            def delete_kb(kid=kid):
                for ds in agent.list_data_sources(knowledgeBaseId=kid).get("dataSourceSummaries", []):
                    agent.delete_data_source(knowledgeBaseId=kid, dataSourceId=ds["dataSourceId"])
                agent.delete_knowledge_base(knowledgeBaseId=kid)
                wait_gone(lambda: agent.get_knowledge_base(knowledgeBaseId=kid), "base de connaissances", 300)
            plan("Bedrock", f"base de connaissances {kb['name']} et sa source de données", delete_kb)
    vectors = client("s3vectors")
    for vb in vectors.list_vector_buckets().get("vectorBuckets", []):
        if vb["vectorBucketName"].startswith(PREFIX):
            name = vb["vectorBucketName"]

            def delete_vectors(name=name):
                for idx in vectors.list_indexes(vectorBucketName=name).get("indexes", []):
                    vectors.delete_index(vectorBucketName=name, indexName=idx["indexName"])
                vectors.delete_vector_bucket(vectorBucketName=name)
            plan("Bedrock", f"bucket vectoriel {name} et ses index", delete_vectors)


def discover_storage(state: dict) -> None:
    s3 = client("s3")
    for b in s3.list_buckets().get("Buckets", []):
        name = b["Name"]
        if not name.startswith(PREFIX) or name.startswith(f"{PREFIX}-tfstate"):
            continue

        def delete_bucket(name=name):
            bucket = __import__("boto3").resource("s3", region_name=REGION).Bucket(name)
            bucket.object_versions.delete()
            bucket.objects.all().delete()
            bucket.delete()
        plan("Stockage", f"bucket {name} (vidé puis supprimé)", delete_bucket)
    ecr = client("ecr")
    repos = [r["repositoryName"] for r in paginate(ecr.describe_repositories, "repositories")
             if r["repositoryName"].startswith(PREFIX)]
    if repos:
        def delete_repos(repos=repos):
            for n in repos:
                try:
                    ecr.delete_repository(repositoryName=n, force=True)
                except ecr.exceptions.RepositoryNotFoundException:
                    pass                         # déjà supprimé avec la pile du CLI AgentCore
        plan("Stockage", f"{len(repos)} dépôts ECR et leurs images (shopassist/default/*, shopassist-api)", delete_repos)


def discover_front_api(state: dict) -> None:
    if arn := state.get("API_SERVICE_ARN"):
        plan("API et Console", "service ECS Express shopassist-api (tâche et équilibreur de charge)",
             lambda: client("ecs").delete_express_gateway_service(serviceArn=arn))
    cf = client("cloudfront")
    if dist := state.get("FRONT_DISTRIBUTION_ID"):
        def delete_dist():
            cur = cf.get_distribution_config(Id=dist)
            if cur["DistributionConfig"]["Enabled"]:
                cur["DistributionConfig"]["Enabled"] = False
                cf.update_distribution(Id=dist, IfMatch=cur["ETag"], DistributionConfig=cur["DistributionConfig"])
                say("    désactivation CloudFront en cours (15 min environ)…")
            cf.get_waiter("distribution_deployed").wait(Id=dist, WaiterConfig={"Delay": 30, "MaxAttempts": 60})
            cf.delete_distribution(Id=dist, IfMatch=cf.get_distribution_config(Id=dist)["ETag"])
        plan("API et Console", "distribution CloudFront (désactivation puis suppression)", delete_dist)
    for oac in cf.list_origin_access_controls().get("OriginAccessControlList", {}).get("Items", []) or []:
        if oac["Name"].startswith(PREFIX):
            plan("API et Console", f"contrôle d'accès à l'origine {oac['Name']}",
                 lambda oid=oac["Id"]: cf.delete_origin_access_control(Id=oid, IfMatch=cf.get_origin_access_control(Id=oid)["ETag"]))


def discover_identity(state: dict) -> None:
    idp = client("cognito-idp")
    for p in idp.list_user_pools(MaxResults=60).get("UserPools", []):
        if p["Name"].startswith(PREFIX):
            pid = p["Id"]

            def delete_pool(pid=pid):
                domain = idp.describe_user_pool(UserPoolId=pid)["UserPool"].get("Domain")
                if domain:
                    idp.delete_user_pool_domain(Domain=domain, UserPoolId=pid)
                idp.delete_user_pool(UserPoolId=pid)
            plan("Identité", f"annuaire Cognito {p['Name']} (clients sarah, karim, ops, domaine)", delete_pool)
    sm = client("secretsmanager")
    for s in sm.list_secrets(Filters=[{"Key": "name", "Values": [f"{PREFIX}/"]}]).get("SecretList", []):
        plan("Identité", f"secret {s['Name']} (sans délai de récupération)",
             lambda n=s["Name"]: sm.delete_secret(SecretId=n, ForceDeleteWithoutRecovery=True))
    lam = client("lambda")
    for f in paginate(lam.list_functions, "Functions"):
        if f["FunctionName"].startswith(f"{PREFIX}-"):
            plan("Identité", f"Lambda {f['FunctionName']}", lambda n=f["FunctionName"]: lam.delete_function(FunctionName=n))


def discover_logs() -> None:
    logs = client("logs")
    for source in logs.describe_delivery_sources().get("deliverySources", []):
        if source["name"].startswith(PREFIX):
            def delete_delivery(name=source["name"]):
                for d in logs.describe_deliveries().get("deliveries", []):
                    if d.get("deliverySourceName") == name:
                        logs.delete_delivery(id=d["id"])
                logs.delete_delivery_source(name=name)
            plan("Journaux", f"livraison des journaux {source['name']}", delete_delivery)
    for dest in logs.describe_delivery_destinations().get("deliveryDestinations", []):
        if dest["name"].startswith(PREFIX):
            plan("Journaux", f"destination de journaux {dest['name']}",
                 lambda n=dest["name"]: logs.delete_delivery_destination(name=n))
    prefixes = ["/aws/bedrock-agentcore/runtimes/shopassist_", f"/aws/vendedlogs/bedrock-agentcore/gateway/{PREFIX}",
                "/aws/bedrock-agentcore/evaluations/results/", f"/aws/lambda/{PREFIX}-", "/aws/ecs/default/shopassist-api",
                "/aws/codebuild/AgentCore-shopassist", "/aws/lambda/AgentCore-shopassist"]
    groups = []
    for prefix in prefixes:
        groups += [g["logGroupName"] for g in paginate(logs.describe_log_groups, "logGroups", logGroupNamePrefix=prefix)]
    if groups:
        def delete_groups(groups=groups):
            for g in groups:
                try:
                    logs.delete_log_group(logGroupName=g)
                except logs.exceptions.ResourceNotFoundException:
                    pass
        plan("Journaux", f"{len(groups)} groupes de journaux (runtimes, passerelle, évaluations, Lambda, ECS, CodeBuild)",
             delete_groups)


def discover_roles() -> None:
    iam = client("iam")
    roles = [r["RoleName"] for page in iam.get_paginator("list_roles").paginate() for r in page["Roles"]
             if r["RoleName"].startswith(f"{PREFIX}-")]
    if not roles:
        return

    def delete_roles(roles=sorted(roles)):
        for role in roles:
            for p in iam.list_role_policies(RoleName=role)["PolicyNames"]:
                iam.delete_role_policy(RoleName=role, PolicyName=p)
            for p in iam.list_attached_role_policies(RoleName=role)["AttachedPolicies"]:
                iam.detach_role_policy(RoleName=role, PolicyArn=p["PolicyArn"])
            iam.delete_role(RoleName=role)
    short = ", ".join(r[len(PREFIX) + 1:] for r in sorted(roles))
    plan("IAM", f"{len(roles)} rôles shopassist-* ({short})"[:110], delete_roles)


def main() -> int:
    state = load_state()
    discover_agentcore(state)
    discover_stacks()
    discover_bedrock()
    discover_front_api(state)
    discover_identity(state)
    discover_storage(state)
    discover_logs()
    discover_roles()
    say(f"{'Plan (DRY_RUN=1, rien n’est supprimé)' if DRY else 'Destruction'} : {len(PLAN)} ressources")
    failures = 0
    for _category, label, action in PLAN:
        if DRY:
            say(f"  à supprimer : {label}")
            continue
        try:
            action()
            say(f"  supprimé : {label}")
        except Exception as exc:      # on continue : une ressource déjà partie ne bloque pas les suivantes
            failures += 1
            say(f"  échec : {label} ({type(exc).__name__} : {str(exc)[:120]})")
    say("Conservés : bucket du state Terraform, pile CDKToolkit, Transaction Search et groupe aws/spans")
    if not DRY and not failures and STATE.exists():
        STATE.unlink()
        say("Fichier d'état .aws-manual.env supprimé")
    elif not DRY and failures:
        say(f"{failures} échec(s) : relancer make aws-destroy-manual (les ressources supprimées ne réapparaissent pas)")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
