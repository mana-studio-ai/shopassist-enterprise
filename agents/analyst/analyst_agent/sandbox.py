"""Exécution du code généré par l'agent, hors du processus de l'agent.

En local : un processus Python séparé, en mode isolé (-I), sans variables d'environnement, avec une limite de
temps et de mémoire, et sans accès réseau (socket désactivé). En cloud : AgentCore Code Interpreter (mode
Sandbox), Code Interpreter de Foundry ou Code Execution d'Agent Runtime, selon SANDBOX_BACKEND.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

_PRELUDE = """
import socket, resource
resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
def _blocked(*a, **k):
    raise PermissionError("Accès réseau interdit dans le bac à sable")
socket.socket = _blocked
socket.create_connection = _blocked
import json
DATA = json.loads(open(__import__('sys').argv[1]).read())
"""


def run_code(code: str, data: dict, timeout_s: int = 10) -> dict:
    """Exécute `code` avec `DATA` disponible et renvoie la sortie standard (ou l'erreur)."""
    with tempfile.TemporaryDirectory() as tmp:
        data_path, code_path = os.path.join(tmp, "data.json"), os.path.join(tmp, "job.py")
        with open(data_path, "w") as f:
            json.dump(data, f)
        with open(code_path, "w") as f:
            f.write(_PRELUDE + "\n" + code)
        try:
            proc = subprocess.run([sys.executable, "-I", code_path, data_path], cwd=tmp, env={},
                                  capture_output=True, text=True, timeout=timeout_s)
        except subprocess.TimeoutExpired:
            return {"ok": False, "stdout": "", "error": f"Temps d'exécution dépassé ({timeout_s} s)"}
    return {"ok": proc.returncode == 0, "stdout": proc.stdout.strip(), "error": proc.stderr.strip()[-500:]}
