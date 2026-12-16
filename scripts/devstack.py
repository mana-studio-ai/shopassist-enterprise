"""Lance toute la pile locale sans Docker (un processus par composant, chacun dans son environnement).

Utilisé par les tests de l'API, `make scenarios BACKEND=local`, `make dev` et `make dev-naive`.

Ports : 8100 (MCP) et 9001 à 9004 (agents) par défaut. Avec DEV_PORT_BASE=9010 : MCP sur 9110, agents
sur 9011 à 9014 (utile si un port est déjà pris, ou pour faire tourner les versions stricte et naïve ensemble).
Modèle : LLM_PROVIDER pour tous les composants, ou LLM_PROVIDER_<COMPOSANT> pour un seul (ex. LLM_PROVIDER_ORDERS).
"""
from __future__ import annotations

import argparse
import os
import signal
import socket
import subprocess
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
COMPONENTS = {
    "mcp": ("mcp-servers/orders", "orders_mcp.server"),
    "orders": ("agents/orders-strands", "orders_agent.server"),
    "knowledge": ("agents/knowledge-adk", "knowledge_agent.server"),
    "refund": ("agents/refund-maf", "refund_agent.server"),
    "analyst": ("agents/analyst", "analyst_agent.server"),
    "loyalty_tools": ("challenge/loyalty-agent", "loyalty_agent.server"),   # défi final : LOYALTY_MODE=mcp
    "loyalty": ("challenge/loyalty-agent", "loyalty_agent.server"),
}
SERVERS = {"mcp", "loyalty_tools"}         # serveurs d'outils (MCP) : pas de carte d'agent, hors catalogue

DEFAULT_PORTS = {"mcp": 8100, "orders": 9001, "knowledge": 9002, "refund": 9003, "analyst": 9004,
                 "loyalty_tools": 8105, "loyalty": 9005}
OFFSETS = {"mcp": 100, "orders": 1, "knowledge": 2, "refund": 3, "analyst": 4, "loyalty_tools": 105, "loyalty": 5}


def dev_ports(base: str | int | None = None) -> dict[str, int]:
    """Ports de la pile : valeurs par défaut, ou décalées à partir de DEV_PORT_BASE."""
    base = os.getenv("DEV_PORT_BASE", "") if base is None else base
    if str(base).strip() == "":
        return dict(DEFAULT_PORTS)
    return {name: int(base) + offset for name, offset in OFFSETS.items()}


def provider_for(name: str) -> str:
    return os.getenv(f"LLM_PROVIDER_{name.upper()}") or os.getenv("LLM_PROVIDER", "fake")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait(url: str, tries: int = 150) -> None:
    import urllib.request
    for _ in range(tries):
        try:
            urllib.request.urlopen(url, timeout=1)
            return
        except Exception:
            time.sleep(0.1)
    raise RuntimeError(f"{url} ne répond pas")


def start(catalog_path: Path, strict: bool = True, ports: dict | None = None) -> list[subprocess.Popen]:
    ports = ports or {name: free_port() for name in COMPONENTS}
    mcp_url = f"http://127.0.0.1:{ports['mcp']}/mcp"
    procs = []
    for name, (folder, module) in COMPONENTS.items():
        env = {**os.environ, "PORT": str(ports[name]), "LLM_PROVIDER": provider_for(name),
               "TOOLS_GATEWAY_URL": mcp_url, "PUBLIC_URL": f"http://127.0.0.1:{ports[name]}/",
               "STRICT_IDENTITY": "true" if strict else "false",
               "LOYALTY_TOOLS_URL": f"http://127.0.0.1:{ports['loyalty_tools']}/mcp"}
        if name == "loyalty_tools":
            env["LOYALTY_MODE"] = "mcp"
        python = ROOT / folder / ".venv" / "bin" / "python"
        if not python.exists():
            raise SystemExit(f"Environnement manquant pour {folder} : lancez make install")
        cmd = [str(python), "-m", module]
        if os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):      # module 13 : lanceur instrumenté (traces, métriques)
            cmd = [str(python), "-m", "shopassist_domain.otel", module]
            env.update({"OTEL_SERVICE_NAME": f"shopassist-{name}",
                        # Agent Framework : spans gen_ai.* (contenu des messages inclus, masqué à l'export)
                        "ENABLE_INSTRUMENTATION": "true", "ENABLE_SENSITIVE_DATA": "true",
                        # Strands, ADK : conventions GenAI les plus récentes
                        "OTEL_SEMCONV_STABILITY_OPT_IN": "gen_ai_latest_experimental",
                        # spans internes du SDK A2A (files d'événements) : trop de bruit pour l'astreinte
                        "OTEL_INSTRUMENTATION_A2A_SDK_ENABLED": "false"})
        procs.append(subprocess.Popen(cmd, cwd=ROOT / folder, env=env,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    for name in COMPONENTS:
        if name not in SERVERS:
            wait(f"http://127.0.0.1:{ports[name]}/.well-known/agent-card.json")
    catalog_path.write_text(yaml.safe_dump({"agents": {
        name: {"url": f"http://127.0.0.1:{ports[name]}", "protocol": "0.3" if name == "orders" else "1.0"}
        for name in COMPONENTS if name not in SERVERS}}))
    return procs


def stop(procs: list[subprocess.Popen]) -> None:
    for p in procs:
        p.terminate()


def _interrupt(*_) -> None:
    raise KeyboardInterrupt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--naive", action="store_true", help="version naïve, sans contrôle d'identité (module 1)")
    parser.add_argument("--catalog", default=str(ROOT / "config" / "agents.dev.yaml"), help="catalogue à écrire")
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, _interrupt)  # un kill arrête aussi les agents, comme Ctrl+C
    path = Path(args.catalog).resolve()
    ports = dev_ports()
    procs = start(path, strict=not args.naive, ports=ports)
    print(f"Pile locale démarrée ({'naïve' if args.naive else 'stricte'}). Ports : "
          + ", ".join(f"{n} {p}" for n, p in ports.items()) + f". Catalogue : {path}. Ctrl+C pour arrêter.", flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        stop(procs)
