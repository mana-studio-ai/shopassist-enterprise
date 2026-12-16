"""Gouvernance du parc d'agents (module 17).

    sheet AGENT          fiche d'un agent (config/governance.yaml)
    report [--live]      registre consolidé ; avec --live, comparé à ce qui tourne sur les trois clouds
    registries           ce que chaque registre de cloud sait d'un agent (AgentCore, Entra Agent ID, Agent Registry)
    policy-test          tente de créer une ressource hors de l'UE sur chaque cloud : elle doit être refusée
    audit                qui a modifié les garde-fous ? (CloudTrail, journal d'activité Azure, Cloud Audit Logs)
    teardown-check       ce qui reste (et coûte) après make teardown-all

Rien d'identifiant n'est affiché : numéros de compte, abonnements, GUID et e-mails sont masqués.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
GOV = yaml.safe_load((ROOT / "config" / "governance.yaml").read_text())
AGENTS: dict = GOV["agents"]
ROLES: dict = GOV.get("roles", {})
CLOUD_NAMES = {"aws": "AWS", "azure": "Azure", "gcp": "Google Cloud"}
AWS_REGION = os.getenv("AWS_REGION", "eu-central-1")
AWS_PROFILE = os.getenv("AWS_PROFILE", "formation")
RG = os.getenv("AZURE_RG", "rg-shopassist-dev")
GCP_REGION = os.getenv("GCP_REGION", "europe-west1")
PREFIX = os.getenv("AGENTCORE_PREFIX", "shopassist_dev_")

_ACCOUNT = re.compile(r"(?<![\d.])\d{12}(?!\d)")
_GUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_SUB = re.compile(r"/subscriptions/[^/\s\"']+", re.I)
_IP = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")


def mask(text: str) -> str:
    text = _SUB.sub("/subscriptions/…", str(text))
    text = _ACCOUNT.sub("<compte>", text)
    text = _GUID.sub(lambda m: m.group()[:4] + "…", text)
    text = _IP.sub("<ip>", text)
    return _EMAIL.sub("<utilisateur>", text)


def say(text: str = "") -> None:
    print(mask(text), flush=True)


def table(rows: list[list], headers: list[str]) -> None:
    cells = [headers] + [[str(c) for c in r] for r in rows]
    widths = [max(len(r[i]) for r in cells) for i in range(len(headers))]
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    say(fmt.format(*headers))
    say("  ".join("-" * w for w in widths))
    for r in cells[1:]:
        say(fmt.format(*r))


def run(*cmd: str, check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(list(cmd), capture_output=True, text=True, check=check)


def az(*args: str):
    r = run("az", *args, "-o", "json", "--only-show-errors")
    if r.returncode:
        raise RuntimeError(r.stderr.strip().splitlines()[-1] if r.stderr.strip() else "az : échec")
    return json.loads(r.stdout or "null")


def gcloud(*args: str):
    r = run("gcloud", *args, "--format=json", "--quiet")
    if r.returncode:
        raise RuntimeError(r.stderr.strip().splitlines()[-1] if r.stderr.strip() else "gcloud : échec")
    return json.loads(r.stdout or "null")


def gcp_project() -> str:
    return os.getenv("GOOGLE_CLOUD_PROJECT") or run("gcloud", "config", "get-value", "project").stdout.strip()


def boto(service: str, region: str | None = None):
    import boto3
    return boto3.Session(profile_name=AWS_PROFILE, region_name=region or AWS_REGION).client(service)


def next_review(a: dict) -> date:
    every = a.get("review_every_days", ROLES.get("review_every_days", 90))
    return date.fromisoformat(str(a["last_access_review"])) + timedelta(days=every)


# --- 17.1 Fiche d'agent ----------------------------------------------------------------------------------
def sheet(args) -> None:
    a = AGENTS.get(args.agent)
    if not a:
        raise SystemExit(f"Agent inconnu : {args.agent} (agents : {', '.join(AGENTS)})")
    review = next_review(a)
    late = (date.today() - review).days
    rows = [
        ("Finalité", a["purpose"]), ("Cloud", CLOUD_NAMES[a["cloud"]]), ("Statut", a["status"]),
        ("Propriétaire", a["owner"]), ("Sécurité", ROLES.get("security", "?")), ("DPO", ROLES.get("dpo", "?")),
        ("Risque (AI Act)", a["risk"]), ("Modèle", a["model"]), ("Identité", a["identity"]),
        ("Outils", ", ".join(a["tools"])), ("Données", ", ".join(a["data"])), ("Version", a["version"]),
        ("Dernière évaluation", a["last_eval"]), ("Dernier red teaming", a["last_redteam"]),
        ("Revue des accès", f"{a['last_access_review']} → prochaine le {review}"
                            + (f" (en retard de {late} jours)" if late > 0 else "")),
    ]
    say(f"Fiche de l'agent {args.agent}")
    width = max(len(k) for k, _ in rows)
    for k, v in rows:
        say(f"  {k:<{width}}  {v}")


# --- 17.2 Registres --------------------------------------------------------------------------------------
def aws_agents() -> dict[str, dict]:
    """Runtimes AgentCore du projet et leurs étiquettes Owner et Agent."""
    ctl, found, token = boto("bedrock-agentcore-control"), {}, None
    while True:
        page = ctl.list_agent_runtimes(**({"nextToken": token} if token else {}))
        for rt in page.get("agentRuntimes", []):
            name = rt["agentRuntimeName"]
            if not name.startswith(PREFIX) or name.startswith(PREFIX + "mcp_"):   # les serveurs MCP ont leur registre d'outils
                continue
            tags = ctl.list_tags_for_resource(resourceArn=rt["agentRuntimeArn"]).get("tags", {})
            agent = tags.get("Agent") or name[len(PREFIX):]
            found[agent] = {"owner": tags.get("Owner", "—"), "where": "AgentCore Runtime",
                            "version": rt.get("agentRuntimeVersion", "?"), "status": rt.get("status", "?")}
        token = page.get("nextToken")
        if not token:
            return found


def azure_agents() -> dict[str, dict]:
    """Agents du projet Foundry, et leur identité d'agent Entra (Agent ID) avec ses propriétaires."""
    if not os.getenv("AZURE_AI_ACCOUNT"):   # ressource et projet Foundry du groupe (Terraform : shopassist-tf)
        acc = az("cognitiveservices", "account", "list", "-g", RG, "--query", "[0].{n:name,id:id}")
        projects = az("rest", "--method", "get", "--url",
                      f"https://management.azure.com{acc['id']}/projects?api-version=2025-06-01").get("value", [])
        os.environ["AZURE_AI_ACCOUNT"] = acc["n"]
        os.environ["AZURE_AI_PROJECT"] = projects[0]["name"].split("/")[-1] if projects else "shopassist-dev"
    sys.path.insert(0, str(ROOT / "scripts" / "azure"))
    import manual6  # noqa: E402  (API Foundry déjà écrite au module 6)
    found = {}
    for agent in (manual6.project_call("get", "/agents") or {}).get("data", []):
        name = agent.get("name", "?")
        principal = (agent.get("instance_identity") or {}).get("principal_id") or manual6._find(
            agent, "principal_id", "principalId", "agent_identity_id")
        owner = "—"
        if principal:
            try:
                sp = az("rest", "--method", "get", "--url",
                        f"https://graph.microsoft.com/beta/servicePrincipals/{principal}?$select=displayName,tags")
                owner = next((t.split("=", 1)[1] for t in sp.get("tags", []) if t.startswith("Owner=")), "—")
            except RuntimeError:
                pass
        found[name] = {"owner": owner, "where": "Foundry + Entra Agent ID" if principal else "Foundry",
                       "version": str(manual6._find(agent, "version") or "?"), "status": "?"}
    return found


def gcp_agents() -> dict[str, dict]:
    """Agents enregistrés dans Agent Registry (les agents d'Agent Runtime s'y inscrivent seuls)."""
    found = {}
    for loc in (GCP_REGION, "eu", "global"):
        try:
            items = gcloud("agent-registry", "agents", "list", f"--location={loc}", f"--project={gcp_project()}")
        except RuntimeError:
            continue
        for item in items or []:
            text = json.dumps(item).lower()
            if "googleapis.com:locations:global" in text:   # agents fournis par Google (Workspace), pas les nôtres
                continue
            name = next((n for n in AGENTS if n in text), item.get("displayName") or item.get("name", "?").split("/")[-1])
            labels = item.get("labels") or {}
            found.setdefault(name, {"owner": labels.get("owner", "—"), "where": f"Agent Registry ({loc})",
                                    "version": item.get("version", "?"), "status": "?"})
    return found


def discover() -> dict[str, dict[str, dict]]:
    live = {}
    for cloud, fn in (("aws", aws_agents), ("azure", azure_agents), ("gcp", gcp_agents)):
        try:
            live[cloud] = fn()
        except Exception as exc:  # un cloud injoignable ne doit pas masquer les deux autres
            say(f"  {CLOUD_NAMES[cloud]} : registre illisible ({str(exc)[:80]})")
            live[cloud] = None
    return live


def report(args) -> None:
    today = date.today()
    if not args.live:
        rows, late = [], 0
        for name, a in AGENTS.items():
            review = next_review(a)
            late += review < today
            rows.append([name, CLOUD_NAMES[a["cloud"]], a["owner"], a["version"], a["last_eval"],
                         f"{review}{'  EN RETARD' if review < today else ''}"])
        table(rows, ["Agent", "Cloud", "Propriétaire", "Version", "Évaluation", "Prochaine revue"])
        say(f"\n{late} revue(s) d'accès en retard.")
        return
    say("Registre déclaré (config/governance.yaml) comparé aux registres des trois clouds")
    live = discover()
    names = list(AGENTS) + sorted({n for c in live.values() if c for n in c} - set(AGENTS))
    rows, gaps = [], []
    for name in names:
        a = AGENTS.get(name)
        row = [name, CLOUD_NAMES[a["cloud"]] if a else "—"]
        for cloud in ("aws", "azure", "gcp"):
            got = (live.get(cloud) or {}).get(name)
            if live.get(cloud) is None:
                row.append("?")
            elif not got:
                row.append("·")
                if a and a["cloud"] == cloud:
                    gaps.append(f"{name} : déclaré sur {CLOUD_NAMES[cloud]}, introuvable dans son registre")
            else:
                row.append("oui" if got["owner"] == "—" else f"oui ({got['owner']})")
                if not a:
                    gaps.append(f"{name} : tourne sur {CLOUD_NAMES[cloud]} sans fiche (agent fantôme)")
                elif a["cloud"] != cloud:
                    gaps.append(f"{name} : copie sur {CLOUD_NAMES[cloud]} hors registre (à retirer ou à déclarer)")
                elif got["owner"] not in ("—", a["owner"]):
                    gaps.append(f"{name} : propriétaire {got['owner']} sur {CLOUD_NAMES[cloud]}, {a['owner']} dans la fiche")
        if a and next_review(a) < today:
            gaps.append(f"{name} : revue des accès en retard de {(today - next_review(a)).days} jours ({a['owner']})")
        rows.append(row)
    table(rows, ["Agent", "Déclaré", "AWS", "Azure", "Google Cloud"])
    gaps += entra_orphans()
    say(f"\n{len(gaps)} écart(s) :" if gaps else "\nAucun écart.")
    for g in gaps:
        say(f"  - {g}")


def entra_orphans() -> list[str]:
    """Identités d'agents Entra dont la ressource Foundry n'existe plus."""
    try:
        data = az("rest", "--method", "get", "--url",
                  "https://graph.microsoft.com/beta/servicePrincipals/microsoft.graph.agentIdentity?$select=tags&$top=100")
        accounts = {a["name"] for a in az("cognitiveservices", "account", "list") or []}
    except RuntimeError:
        return []
    orphans: dict[str, int] = {}
    for sp in data.get("value", []):
        tags = dict(x.split(":", 1) for x in sp.get("tags") or [] if ":" in x)
        acc = tags.get("accountName")
        if acc and acc not in accounts:
            orphans[acc] = orphans.get(acc, 0) + 1
    return [f"Entra : {n} identité(s) d'agents orpheline(s), ressource Foundry {acc} supprimée" for acc, n in orphans.items()]


def registries(args) -> None:
    """Ce que chaque registre de cloud sait d'un même agent."""
    name = args.agent
    say(f"AWS · AgentCore Runtime · {PREFIX}{name}")
    try:
        ctl = boto("bedrock-agentcore-control")
        rt = next(r for r in ctl.list_agent_runtimes()["agentRuntimes"] if r["agentRuntimeName"] == PREFIX + name)
        d = ctl.get_agent_runtime(agentRuntimeId=rt["agentRuntimeId"])
        tags = ctl.list_tags_for_resource(resourceArn=rt["agentRuntimeArn"]).get("tags", {})
        say(f"  version {d.get('agentRuntimeVersion')} · {d.get('status')} · rôle {d['roleArn'].split('/')[-1]}")
        say("  étiquettes : " + ", ".join(f"{k}={v}" for k, v in sorted(tags.items())))
    except Exception as exc:
        say(f"  introuvable ({str(exc)[:70]})")
    say("\nAzure · Entra Agent ID · identités d'agents du locataire")
    try:
        data = az("rest", "--method", "get", "--url",
                  "https://graph.microsoft.com/beta/servicePrincipals/microsoft.graph.agentIdentity"
                  "?$select=displayName,accountEnabled,createdDateTime,tags&$top=50")
        rows = []
        for sp in data.get("value", []):
            tags = dict(t.split(":", 1) for t in sp.get("tags") or [] if ":" in t)
            rows.append([tags.get("agentName", sp["displayName"]), tags.get("accountName", "?"), tags.get("projectName", "?"),
                         "oui" if sp.get("accountEnabled") else "non", (sp.get("createdDateTime") or "?")[:10]])
        if rows:
            table(sorted(rows, key=lambda r: (r[1], r[2], r[0])), ["Agent", "Ressource Foundry", "Projet", "Active", "Créée le"])
        if not data.get("value"):
            say("  aucune identité d'agent")
    except RuntimeError as exc:
        say(f"  illisible ({str(exc)[:70]})")
    say(f"\nGoogle Cloud · Agent Registry · {GCP_REGION}")
    try:
        for item in gcloud("agent-registry", "agents", "list", f"--location={GCP_REGION}", f"--project={gcp_project()}") or []:
            say(f"  {item.get('displayName') or item.get('name', '?').split('/')[-1]} · "
                f"{item.get('agentId', item.get('urn', ''))[:60]}")
    except RuntimeError as exc:
        say(f"  illisible ({str(exc)[:70]})")


# --- 17.3 Politiques d'organisation -----------------------------------------------------------------------
def policy_test(args) -> None:
    """Une ressource hors de l'UE, sur chaque cloud : la politique doit la refuser. Supprimée si acceptée."""
    stamp = datetime.now().strftime("%H%M%S")
    results = []
    if args.cloud in ("all", "azure"):
        name = f"shopassistus{stamp}"
        say(f"Azure : compte de stockage {name} en eastus (groupe {RG})")
        r = run("az", "storage", "account", "create", "-n", name, "-g", RG, "-l", "eastus", "--sku", "Standard_LRS",
                "--only-show-errors", "-o", "none")
        refused = r.returncode != 0
        why = next((ln for ln in r.stderr.splitlines() if "RequestDisallowedByPolicy" in ln or "policy" in ln.lower()), r.stderr.strip()[:160])
        m = re.search(r'"policyAssignment":\{"name":"([^"]+)"', r.stderr)
        if "RequestDisallowedByPolicy" in r.stderr:
            why = "RequestDisallowedByPolicy, affectation « " + (m.group(1) if m else "?") + " »"
        say(f"  → {'REFUSÉ' if refused else 'ACCEPTÉ'} : {why[:150] if refused else 'aucune politique ne s’applique'}")
        if not refused:
            run("az", "storage", "account", "delete", "-n", name, "-g", RG, "--yes")
        results.append(refused)
    if args.cloud in ("all", "gcp"):
        bucket = f"gs://shopassist-us-{stamp}"
        say(f"\nGoogle Cloud : bucket {bucket} en us-east1")
        r = run("gcloud", "storage", "buckets", "create", bucket, "--location=us-east1", f"--project={gcp_project()}")
        refused = r.returncode != 0
        why = next((ln for ln in r.stderr.splitlines() if "constraint" in ln.lower() or "location" in ln.lower()), r.stderr.strip()[:160])
        say(f"  → {'REFUSÉ' if refused else 'ACCEPTÉ'} : {why[:150] if refused else 'aucune politique ne s’applique'}")
        if not refused:
            run("gcloud", "storage", "buckets", "delete", bucket, "--quiet")
        results.append(refused)
    if args.cloud in ("all", "aws"):
        bucket = f"shopassist-us-{stamp}"
        try:
            session, who_ = guarded_session(), "rôle de l'équipe projet"
        except Exception:
            import boto3
            session, who_ = boto3.Session(profile_name=AWS_PROFILE), "session d'administration, rôle d'équipe absent"
        say(f"\nAWS : bucket S3 {bucket} en us-east-1 ({who_})")
        try:
            s3 = session.client("s3", region_name="us-east-1")
            s3.create_bucket(Bucket=bucket)
            say("  → ACCEPTÉ : aucune politique ne s’applique")
            s3.delete_bucket(Bucket=bucket)
            results.append(False)
        except Exception as exc:
            msg = str(exc)
            if "explicit deny" in msg:
                msg = "AccessDenied, refus explicite d'une politique (garde-fou-regions-ue)"
            say(f"  → REFUSÉ : {msg[msg.find('AccessDenied'):][:150] if 'AccessDenied' in msg else msg[:150]}")
            results.append(True)
    if args.cloud in ("all", "gcp") and args.keys:
        sa = f"shopassist-analyst@{gcp_project()}.iam.gserviceaccount.com"
        say(f"\nGoogle Cloud : clé téléchargeable pour le compte de service shopassist-analyst")
        import tempfile
        keyfile = Path(tempfile.mkdtemp()) / "cle.json"
        r = run("gcloud", "iam", "service-accounts", "keys", "create", str(keyfile), f"--iam-account={sa}",
                f"--project={gcp_project()}")
        keyfile.unlink(missing_ok=True)
        refused = r.returncode != 0
        why = next((ln for ln in r.stderr.splitlines() if "constraint" in ln.lower() or "precondition" in ln.lower()),
                   r.stderr.strip()[:160])
        say(f"  → {'REFUSÉ' if refused else 'ACCEPTÉ'} : {why[:150] if refused else 'clé créée'}")
        if not refused:
            for k in gcloud("iam", "service-accounts", "keys", "list", f"--iam-account={sa}", "--managed-by=user") or []:
                run("gcloud", "iam", "service-accounts", "keys", "delete", k["name"].split("/")[-1], f"--iam-account={sa}", "--quiet")
        results.append(refused)
    say(f"\n{sum(results)}/{len(results)} création(s) interdite(s) refusée(s).")


def guarded_session():
    """Session de l'équipe projet : rôle shopassist-equipe-projet, soumis au garde-fou de région (infra/envs/governance)."""
    import boto3
    base = boto3.Session(profile_name=AWS_PROFILE, region_name=AWS_REGION)
    account = base.client("sts").get_caller_identity()["Account"]
    creds = base.client("sts").assume_role(RoleArn=f"arn:aws:iam::{account}:role/shopassist-equipe-projet",
                                           RoleSessionName="policy-test")["Credentials"]
    return boto3.Session(aws_access_key_id=creds["AccessKeyId"], aws_secret_access_key=creds["SecretAccessKey"],
                         aws_session_token=creds["SessionToken"], region_name=AWS_REGION)


# --- 17.4 Audit ------------------------------------------------------------------------------------------
def hand_change(args) -> None:
    """Simule une modification à la main, hors Terraform : chaque garde-fou est affaibli d'un cran."""
    if args.cloud in ("all", "aws"):
        br = boto("bedrock")
        gid = next(g["id"] for g in br.list_guardrails()["guardrails"] if g["name"].startswith("shopassist"))
        g = br.get_guardrail(guardrailIdentifier=gid)
        filters = [{k: f[k] for k in ("type", "inputStrength", "outputStrength") if k in f}
                   for f in g["contentPolicy"]["filters"]]
        for f in filters:
            if f["type"] == "PROMPT_ATTACK":
                before, f["inputStrength"] = f["inputStrength"], "LOW"
        keep = {k: g[k] for k in ("name", "blockedInputMessaging", "blockedOutputsMessaging") if k in g}
        if g.get("kmsKeyArn"):
            keep["kmsKeyId"] = g["kmsKeyArn"]
        extra = {}
        if g.get("sensitiveInformationPolicy"):
            sip = g["sensitiveInformationPolicy"]
            extra["sensitiveInformationPolicyConfig"] = {k: v for k, v in {
                "piiEntitiesConfig": [{k: e[k] for k in ("type", "action") if k in e} for e in sip.get("piiEntities", [])],
                "regexesConfig": [{k: e[k] for k in ("name", "description", "pattern", "action") if k in e}
                                  for e in sip.get("regexes", [])]}.items() if v}
        if g.get("topicPolicy"):
            extra["topicPolicyConfig"] = {"topicsConfig": [{k: tp[k] for k in ("name", "definition", "examples", "type") if k in tp}
                                                           for tp in g["topicPolicy"]["topics"]]}
        if g.get("wordPolicy"):
            wp = g["wordPolicy"]
            extra["wordPolicyConfig"] = {k: v for k, v in {
                "wordsConfig": [{"text": w["text"]} for w in wp.get("words", [])],
                "managedWordListsConfig": [{"type": m["type"]} for m in wp.get("managedWordLists", [])]}.items() if v}
        br.update_guardrail(guardrailIdentifier=gid, contentPolicyConfig={"filtersConfig": filters},
                            **keep, **{k: v for k, v in extra.items() if v})
        say(f"AWS : garde-fou {g['name']} : attaques de prompt {before} → LOW")
    if args.cloud in ("all", "azure"):
        account = az("cognitiveservices", "account", "list", "-g", RG, "--query", "[0].id")
        url = f"https://management.azure.com{account}/raiPolicies/shopassist-guardrail?api-version=2025-06-01"
        pol = az("rest", "--method", "get", "--url", url)
        for f in pol["properties"]["contentFilters"]:
            if f["name"] == "Jailbreak":
                f["blocking"], f["enabled"] = False, False
        body = {"properties": {k: pol["properties"][k] for k in ("basePolicyName", "mode", "contentFilters", "customBlocklists")
                               if k in pol["properties"]}}
        r = run("az", "rest", "--method", "put", "--url", url, "--body", json.dumps(body), "-o", "none")
        say("Azure : filtre de contenu shopassist-guardrail : bouclier contre le jailbreak désactivé"
            + ("" if r.returncode == 0 else f" (échec : {r.stderr.strip()[:80]})"))
    if args.cloud in ("all", "gcp"):
        import urllib.error
        import urllib.request
        project = gcp_project()
        token = run("gcloud", "auth", "print-access-token").stdout.strip()
        name = f"projects/{project}/locations/{GCP_REGION}/templates/shopassist-armor"
        url = (f"https://modelarmor.{GCP_REGION}.rep.googleapis.com/v1/{name}"
               "?updateMask=filterConfig.piAndJailbreakFilterSettings.confidenceLevel")
        body = json.dumps({"filterConfig": {"piAndJailbreakFilterSettings": {"confidenceLevel": "HIGH"}}}).encode()
        req = urllib.request.Request(url, data=body, method="PATCH", headers={
            "Authorization": f"Bearer {token}", "Content-Type": "application/json", "x-goog-user-project": project})
        try:
            urllib.request.urlopen(req, timeout=30).read()
        except urllib.error.HTTPError as exc:
            raise SystemExit(f"Google Cloud : Model Armor {exc.code} ({exc.reason})")
        say("Google Cloud : modèle Model Armor shopassist-armor : injection de prompt MEDIUM_AND_ABOVE → HIGH")


def who(principal: str) -> str:
    """Personne (session SSO ou utilisateur Entra/Google) ou machine (rôle, identité de pipeline)."""
    p = principal or "?"
    m = re.search(r"AWSReservedSSO_([A-Za-z]+)", p)
    if m:
        return f"personne, SSO {m.group(1).replace('Access', '')}"
    if _EMAIL.search(p):
        return "personne : <utilisateur>"
    if "github" in p.lower() or "cicd" in p.lower() or "pipeline" in p.lower():
        return f"pipeline : {p.split('/')[-2] if p.count('/') >= 2 else p}"
    return f"identité : {p.split('/')[-1]}"


def tool(agent: str) -> str:
    """Outil à l'origine de l'appel, d'après l'agent utilisateur."""
    a = agent.lower()
    for key, label in (("terraform", "Terraform"), ("console", "console"), ("boto", "script Python"),
                       ("aws-cli", "CLI"), ("python-urllib", "script Python"), ("azure-cli", "CLI"), ("gcloud", "gcloud")):
        if key in a:
            return label
    return agent[:24] or "?"


def audit(args) -> None:
    since = datetime.now(timezone.utc) - timedelta(hours=args.hours)
    until = datetime.now(timezone.utc)
    if args.window:   # fenêtre du jour, heure locale : 10:00-11:56
        a, b = args.window.split("-")
        day = datetime.now().astimezone()
        since, until = (day.replace(hour=int(x[:2]), minute=int(x[3:5]), second=0, microsecond=0).astimezone(timezone.utc)
                        for x in (a, b))
    rows = []
    if args.cloud in ("all", "aws"):
        ct = boto("cloudtrail")
        for ev_name in ("UpdateGuardrail", "CreateGuardrailVersion", "DeleteGuardrail"):
            for ev in ct.lookup_events(LookupAttributes=[{"AttributeKey": "EventName", "AttributeValue": ev_name}],
                                       StartTime=since, EndTime=until).get("Events", []):
                detail = json.loads(ev["CloudTrailEvent"])
                ui = detail.get("userIdentity", {})
                principal = (ui.get("sessionContext", {}).get("sessionIssuer", {}) or {}).get("arn") or ui.get("arn", "?")
                params = detail.get("requestParameters") or {}
                change = ""
                for f in (params.get("contentPolicyConfig") or {}).get("filtersConfig", []):
                    if f.get("type") == "PROMPT_ATTACK":
                        change = f"PROMPT_ATTACK entrée={f.get('inputStrength')}"
                rows.append([ev["EventTime"].astimezone().strftime("%H:%M:%S"), "AWS", ev_name,
                             who(principal), change or tool(detail.get("userAgent", ""))])
    if args.cloud in ("all", "azure"):
        start = since.strftime("%Y-%m-%dT%H:%M:%SZ")
        end = until.strftime("%Y-%m-%dT%H:%M:%SZ")
        events = az("monitor", "activity-log", "list", "--start-time", start, "--end-time", end,   # groupe parfois déjà détruit
                    "--namespace", "Microsoft.CognitiveServices", "--max-events", "2000",
                    "--query", "[?contains(operationName.value, 'raiPolicies')]") or []
        for ev in [e for e in events if (e.get("resourceGroupName") or "").lower() == RG.lower()]:
            if ev.get("status", {}).get("value") != "Succeeded":
                continue
            caller = ev.get("caller", "?")
            kind = "personne, Entra ID" if _EMAIL.search(caller) else "identité : " + caller[:8] + "…"
            app = (ev.get("claims") or {}).get("appid", "")
            via = {"04b07795-8ddb-461a-bbee-02f9e1bf7b46": "CLI ou Terraform",
                   "c44b4083-3bb0-49c1-b47d-974e53cbdf3c": "via le portail"}.get(app, "")
            rows.append([datetime.fromisoformat(ev["eventTimestamp"].replace("Z", "+00:00")).astimezone().strftime("%H:%M:%S"),
                         "Azure", "/".join(ev["operationName"]["value"].split("/")[-2:]),
                         kind, via or ev.get("resourceId", "").split("/")[-1]])
    if args.cloud in ("all", "gcp"):
        flt = ('protoPayload.serviceName="modelarmor.googleapis.com" AND protoPayload.methodName:"Template" '
               f'AND timestamp>="{since.strftime("%Y-%m-%dT%H:%M:%SZ")}" AND timestamp<="{until.strftime("%Y-%m-%dT%H:%M:%SZ")}"')
        for ev in gcloud("logging", "read", flt, f"--project={gcp_project()}", "--limit=20") or []:
            pp = ev.get("protoPayload", {})
            if pp.get("methodName", "").endswith(("GetTemplate", "ListTemplates")) or (pp.get("status") or {}).get("code"):
                continue
            principal = pp.get("authenticationInfo", {}).get("principalEmail", "?")
            kind = ("identité : " + principal.split("@")[0]) if "gserviceaccount" in principal else "personne, compte Google"
            ua = (pp.get("requestMetadata") or {}).get("callerSuppliedUserAgent", "")
            mask_fields = tool(ua) if ua else ""
            rows.append([datetime.fromisoformat(ev["timestamp"].replace("Z", "+00:00")[:26] + "+00:00" if "." in ev["timestamp"] else ev["timestamp"].replace("Z", "+00:00")).astimezone().strftime("%H:%M:%S"),
                         "Google", pp.get("methodName", "?").split(".")[-1], kind,
                         mask_fields or pp.get("resourceName", "").split("/")[-1]])
    rows.sort(key=lambda r: r[0])
    rows = [r for i, r in enumerate(rows)   # un même appel journalisé deux fois dans la même seconde
            if not (i and r[1:4] == rows[i - 1][1:4] and abs(int(r[0][-2:]) - int(rows[i - 1][0][-2:])) <= 1
                    and r[0][:-3] == rows[i - 1][0][:-3])]
    say(f"Garde-fous modifiés le {since.astimezone():%d/%m} de {since.astimezone():%H:%M} à {until.astimezone():%H:%M}"
        " (CloudTrail, journal d'activité Azure, Cloud Audit Logs)")
    if rows:
        table(rows, ["Heure", "Cloud", "Action", "Qui", "Outil"])
    else:
        say("  aucune")


def registry_entries(project: str) -> list[dict]:
    """Inscriptions Agent Registry du projet (hors agents fournis par Google)."""
    items = gcloud("agent-registry", "agents", "list", f"--location={GCP_REGION}", f"--project={project}") or []
    return [i for i in items if "googleapis.com:locations:global" not in json.dumps(i)]


def gcp_reasoning_engines(project: str) -> list[str]:
    """Agents déployés sur Agent Runtime (API reasoningEngines de Vertex AI)."""
    import urllib.request
    token = run("gcloud", "auth", "print-access-token").stdout.strip()
    url = (f"https://{GCP_REGION}-aiplatform.googleapis.com/v1/projects/{project}/locations/{GCP_REGION}/reasoningEngines")
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "x-goog-user-project": project})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.loads(r.read() or b"{}")
    return [e.get("displayName", "?") for e in data.get("reasoningEngines", [])]


# --- 17.5 Démonter proprement ------------------------------------------------------------------------------
def agentcore_log_groups() -> list[dict]:
    logs, out, token = boto("logs"), [], None
    while True:
        page = logs.describe_log_groups(logGroupNamePrefix="/aws/bedrock-agentcore", **({"nextToken": token} if token else {}))
        out += page["logGroups"]
        token = page.get("nextToken")
        if not token:
            return out


def project_kms_keys() -> list[str]:
    """Clés KMS client actives, hors socle du compte (IAM Identity Center, amorçage CDK)."""
    kms, keys = boto("kms"), []
    cdk = {a.get("TargetKeyId") for a in kms.list_aliases()["Aliases"] if a["AliasName"].startswith("alias/cdk-")}
    for k in kms.list_keys()["Keys"]:
        m = kms.describe_key(KeyId=k["KeyId"])["KeyMetadata"]
        if m["KeyState"] == "Enabled" and m["KeyManager"] == "CUSTOMER" and k["KeyId"] not in cdk \
                and "Identity Center" not in m.get("Description", ""):
            keys.append(k["KeyId"][:4])
    return keys


def teardown_check(_args) -> None:
    """Ce qui reste après la destruction, et ce qui continue de coûter."""
    left = []
    say("AWS (eu-central-1)")
    checks = [
        ("runtimes AgentCore", lambda: [r["agentRuntimeName"] for r in boto("bedrock-agentcore-control").list_agent_runtimes()["agentRuntimes"]]),
        ("dépôts ECR", lambda: [r["repositoryName"] for r in boto("ecr").describe_repositories()["repositories"]
                                if not r["repositoryName"].startswith("cdk-")]),
        ("services ECS", lambda: [c["clusterName"] for c in boto("ecs").describe_clusters(
            clusters=boto("ecs").list_clusters()["clusterArns"] or ["default"])["clusters"]
            if c.get("activeServicesCount") or c.get("runningTasksCount")]),
        ("garde-fous Bedrock", lambda: [g["name"] for g in boto("bedrock").list_guardrails()["guardrails"]]),
        ("bases de connaissances", lambda: [k["name"] for k in boto("bedrock-agent").list_knowledge_bases()["knowledgeBaseSummaries"]]),
        ("clés KMS actives", lambda: [k for k in project_kms_keys()]),
        ("journaux AgentCore", lambda: [g["logGroupName"] for g in agentcore_log_groups()]),
    ]
    for label, fn in checks:
        try:
            items = fn()
        except Exception as exc:
            items = [f"illisible : {str(exc)[:50]}"]
        shown = ", ".join(str(i)[:38] + ("…" if len(str(i)) > 38 else "") for i in items[:2])
        say(f"  {'OK ' if not items else '!! '} {label} : {len(items)}" + (f" ({shown}{', …' if len(items) > 2 else ''})" if items else ""))
        left += [f"AWS {label}"] if items else []
    say("\nAzure")
    try:
        groups = [g["name"] for g in az("group", "list") if "shopassist" in g["name"].lower()]
        res = az("resource", "list", "-g", RG) if RG in groups else []
        say(f"  {'OK ' if not res else '!! '} ressources dans {RG} : {len(res)}"
            + (f" ({', '.join(r['type'].split('/')[-1] for r in res[:3])})" if res else ""))
        left += ["Azure ressources"] if res else []
        deleted = az("cognitiveservices", "account", "list-deleted")
        say(f"  {'OK ' if not deleted else '!! '} ressources Foundry supprimées mais non purgées : {len(deleted)}")
        left += ["Azure Foundry à purger"] if deleted else []
        orphans = sum(int(g.split(" ")[2]) for g in entra_orphans())
        say(f"  {'OK ' if not orphans else '!! '} identités d'agents Entra orphelines : {orphans}")
        left += ["Entra identités d'agents"] if orphans else []
    except RuntimeError as exc:
        say(f"  illisible ({str(exc)[:70]})")
    say("\nGoogle Cloud")
    project = gcp_project()
    gchecks = [
        ("services Cloud Run", ["run", "services", "list", f"--region={GCP_REGION}"]),
        ("instances Spanner", ["spanner", "instances", "list"]),
        ("dépôts Artifact Registry", ["artifacts", "repositories", "list", f"--location={GCP_REGION}"]),
    ]
    for label, cmd in gchecks:
        try:
            items = gcloud(*cmd, f"--project={project}") or []
        except RuntimeError as exc:
            items = [] if "not enabled" in str(exc) or "SERVICE_DISABLED" in str(exc) else [f"illisible : {str(exc)[:40]}"]
        say(f"  {'OK ' if not items else '!! '} {label} : {len(items)}")
        left += [f"GCP {label}"] if items else []
    try:
        engines = gcp_reasoning_engines(project)
    except Exception as exc:
        engines = [f"illisible : {str(exc)[:40]}"]
    say(f"  {'OK ' if not engines else '!! '} agents Agent Runtime : {len(engines)}" + (f" ({', '.join(engines[:3])})" if engines else ""))
    left += ["GCP agents Agent Runtime"] if engines else []
    try:
        entries = [e.get("displayName", "?") for e in registry_entries(project)]
    except RuntimeError:
        entries = []
    say(f"  {'OK ' if not entries else '!! '} inscriptions Agent Registry : {len(entries)}" + (f" ({', '.join(entries[:2])})" if entries else ""))
    left += ["GCP inscriptions Agent Registry"] if entries else []
    try:
        buckets = [b["name"] for b in gcloud("storage", "buckets", "list", f"--project={project}") or []
                   if "tfstate" not in b["name"] and "state" not in b["name"]]
    except RuntimeError:
        buckets = []
    say(f"  {'OK ' if not buckets else '!! '} buckets (hors state Terraform) : {len(buckets)}")
    left += ["GCP buckets"] if buckets else []
    say(f"\n{'Rien ne reste.' if not left else str(len(left)) + ' point(s) à vérifier :'}")
    for i in range(0, len(left), 3):
        say("  " + ", ".join(left[i:i + 3]))
    say("Conservés volontairement : backends de state Terraform, budgets,")
    say("  socle du compte AWS (IAM Identity Center, amorçage CDK).")


def leftovers(args) -> None:
    """Supprime ce que Terraform ne voit pas : agents déployés par script, images, buckets de Cloud Build,
    ressources Foundry à purger, identités d'agents Entra orphelines, journaux AgentCore."""
    project = gcp_project()
    say("Google Cloud")
    import urllib.request
    token = run("gcloud", "auth", "print-access-token").stdout.strip()
    base = f"https://{GCP_REGION}-aiplatform.googleapis.com/v1/projects/{project}/locations/{GCP_REGION}/reasoningEngines"
    hdr = {"Authorization": f"Bearer {token}", "x-goog-user-project": project}
    with urllib.request.urlopen(urllib.request.Request(base, headers=hdr), timeout=30) as r:
        engines = json.loads(r.read() or b"{}").get("reasoningEngines", [])
    for e in engines:
        req = urllib.request.Request(f"https://{GCP_REGION}-aiplatform.googleapis.com/v1/{e['name']}?force=true",
                                     method="DELETE", headers=hdr)
        urllib.request.urlopen(req, timeout=60).read()
        say(f"  agent Agent Runtime {e.get('displayName')} : supprimé")
    for item in registry_entries(project):
        ref = ((item.get("attributes") or {}).get("agentregistry.googleapis.com/system/RuntimeReference") or {}).get("uri", "")
        if "/services/" in ref:   # inscription manuelle (carte A2A) : le service se supprime
            req = urllib.request.Request("https://agentregistry.googleapis.com/v1/" + ref.split("agentregistry.googleapis.com/")[1],
                                         method="DELETE", headers=hdr)
            urllib.request.urlopen(req, timeout=60).read()
            say(f"  inscription Agent Registry {item.get('displayName', '?')} : inscription manuelle, supprimée")
        else:
            say(f"  inscription Agent Registry {item.get('displayName', '?')} : suit son agent Agent Runtime")
    r = run("gcloud", "artifacts", "repositories", "delete", "shopassist", f"--location={GCP_REGION}",
            f"--project={project}", "--quiet")
    say("  dépôt Artifact Registry shopassist : " + ("supprimé" if r.returncode == 0 else "absent"))
    for b in gcloud("storage", "buckets", "list", f"--project={project}") or []:
        if "state" in b["name"]:
            continue
        r = run("gcloud", "storage", "rm", "-r", f"gs://{b['name']}", "--quiet")
        say(f"  bucket {b['name'].replace(project, '<projet>')} ({b.get('location', '?')}) : "
            + ("supprimé" if r.returncode == 0 else "échec"))
    say("\nAzure")
    for acc in az("cognitiveservices", "account", "list-deleted") or []:
        r = run("az", "cognitiveservices", "account", "purge", "-n", acc["name"], "-l", acc["location"],
                "-g", acc["id"].split("/resourceGroups/")[1].split("/")[0])
        say(f"  ressource Foundry {acc['name']} : " + ("purgée" if r.returncode == 0 else "échec de la purge"))
    accounts = {a["name"] for a in az("cognitiveservices", "account", "list") or []}
    data = az("rest", "--method", "get", "--url",
              "https://graph.microsoft.com/beta/servicePrincipals/microsoft.graph.agentIdentity?$select=id,tags&$top=100")
    removed = 0
    for sp in data.get("value", []):
        tags = dict(x.split(":", 1) for x in sp.get("tags") or [] if ":" in x)
        if tags.get("accountName", "").startswith("shopassist") and tags["accountName"] not in accounts:
            r = run("az", "rest", "--method", "delete", "--url", f"https://graph.microsoft.com/beta/servicePrincipals/{sp['id']}")
            removed += r.returncode == 0
    say(f"  identités d'agents Entra orphelines : {removed} supprimée(s)")
    say("\nAWS")
    logs = boto("logs")
    groups = agentcore_log_groups()
    for g in groups:
        logs.delete_log_group(logGroupName=g["logGroupName"])
    say(f"  groupes de journaux AgentCore : {len(groups)} supprimé(s)")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sheet"); s.add_argument("agent"); s.set_defaults(fn=sheet)
    s = sub.add_parser("report"); s.add_argument("--live", action="store_true"); s.set_defaults(fn=report)
    s = sub.add_parser("registries"); s.add_argument("agent", nargs="?", default="orders"); s.set_defaults(fn=registries)
    s = sub.add_parser("policy-test"); s.add_argument("--cloud", default="all"); s.add_argument("--keys", action="store_true")
    s.set_defaults(fn=policy_test)
    s = sub.add_parser("audit"); s.add_argument("--cloud", default="all"); s.add_argument("--hours", type=int, default=2)
    s.add_argument("--window", help="fenêtre du jour, heure locale : 10:00-11:56"); s.set_defaults(fn=audit)
    s = sub.add_parser("hand-change"); s.add_argument("--cloud", default="all"); s.set_defaults(fn=hand_change)
    s = sub.add_parser("leftovers"); s.set_defaults(fn=leftovers)
    s = sub.add_parser("teardown-check"); s.set_defaults(fn=teardown_check)
    args = p.parse_args()
    args.fn(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
