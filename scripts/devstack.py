"""Lance toute la pile locale sans Docker (un processus par composant, chacun dans son environnement).

Utilisé par les tests de l'API, `make scenarios BACKEND=local` et `make dev`.
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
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
}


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
        env = {**os.environ, "PORT": str(ports[name]), "LLM_PROVIDER": os.getenv("LLM_PROVIDER", "fake"),
               "TOOLS_GATEWAY_URL": mcp_url, "PUBLIC_URL": f"http://127.0.0.1:{ports[name]}/",
               "STRICT_IDENTITY": "true" if strict else "false"}
        python = ROOT / folder / ".venv" / "bin" / "python"
        if not python.exists():
            raise SystemExit(f"Environnement manquant pour {folder} : lancez make install")
        procs.append(subprocess.Popen([str(python), "-m", module], cwd=ROOT / folder, env=env,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    for name in COMPONENTS:
        if name != "mcp":
            wait(f"http://127.0.0.1:{ports[name]}/.well-known/agent-card.json")
    catalog_path.write_text(yaml.safe_dump({"agents": {
        name: {"url": f"http://127.0.0.1:{ports[name]}", "protocol": "0.3" if name == "orders" else "1.0"}
        for name in COMPONENTS if name != "mcp"}}))
    return procs


def stop(procs: list[subprocess.Popen]) -> None:
    for p in procs:
        p.terminate()


if __name__ == "__main__":
    path = ROOT / "config" / "agents.dev.yaml"
    fixed = {"mcp": 8100, "orders": 9001, "knowledge": 9002, "refund": 9003, "analyst": 9004}
    procs = start(path, strict="--naive" not in sys.argv, ports=fixed)
    print(f"Pile locale démarrée. Catalogue : {path}. Ctrl+C pour arrêter.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        stop(procs)
