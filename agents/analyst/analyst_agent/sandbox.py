"""Exécution du code généré par l'agent, hors du processus de l'agent.

En local : un processus Python séparé, en mode isolé (-I), sans variables d'environnement, avec une limite de
temps et de mémoire, et sans accès réseau (socket désactivé). En cloud : AgentCore Code Interpreter (mode
Sandbox), Code Interpreter de Foundry ou Code Execution d'Agent Runtime, selon SANDBOX_BACKEND.
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import time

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


CHART = "chart.png"     # graphique éventuel produit par le code (matplotlib), renvoyé en base64


def run_code(code: str, data: dict, timeout_s: int = 10) -> dict:
    """Exécute `code` avec `DATA` disponible : AgentCore Code Interpreter si CODE_INTERPRETER_ID est défini
    (module 4.8), sinon un processus local isolé. Renvoie la sortie, la durée et le graphique éventuel."""
    if os.getenv("CODE_INTERPRETER_ID"):
        return run_code_agentcore(code, data)
    started = time.perf_counter()
    out = _run_local(code, data, timeout_s)
    return {**out, "backend": "local", "duration_ms": round((time.perf_counter() - started) * 1000)}


def _result(response) -> dict:
    """Dernier événement « result » du flux renvoyé par InvokeCodeInterpreter."""
    last: dict = {}
    for event in response["stream"]:
        if "result" in event:
            last = event["result"]
        for err in ("accessDeniedException", "validationException", "internalServerException",
                    "throttlingException", "resourceNotFoundException"):
            if err in event:
                raise RuntimeError(f"{err} : {event[err].get('message', '')}")
    return last


def run_code_agentcore(code: str, data: dict, client=None) -> dict:
    """AgentCore Code Interpreter (mode SANDBOX, sans réseau) : données écrites dans la session, code exécuté,
    graphique relu, session fermée."""
    if client is None:
        import boto3
        client = boto3.client("bedrock-agentcore", region_name=os.getenv("AWS_REGION", "eu-central-1"))
    ci = os.environ["CODE_INTERPRETER_ID"]
    sid = client.start_code_interpreter_session(codeInterpreterIdentifier=ci, name="analyst",
                                                sessionTimeoutSeconds=300)["sessionId"]
    try:
        call = lambda name, args: _result(client.invoke_code_interpreter(  # noqa: E731
            codeInterpreterIdentifier=ci, sessionId=sid, name=name, arguments=args))
        call("writeFiles", {"content": [{"path": "data.json", "text": json.dumps(data, ensure_ascii=False)}]})
        started = time.perf_counter()
        res = call("executeCode", {"language": "python", "clearContext": True,
                                   "code": "import json\nDATA = json.load(open('data.json'))\n" + code})
        duration = round((time.perf_counter() - started) * 1000)
        sc = res.get("structuredContent") or {}
        ok = not res.get("isError") and sc.get("exitCode", 0) == 0
        chart = None
        if ok:
            files = call("readFiles", {"paths": [CHART]})
            for item in files.get("content", []):
                blob = (item.get("resource") or {}).get("blob") or item.get("data")
                if blob:
                    chart = base64.b64encode(blob).decode()
                    break
        stdout = sc.get("stdout") or " ".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
        return {"ok": ok, "stdout": stdout.strip(), "error": (sc.get("stderr") or "")[-500:], "backend": "agentcore",
                "duration_ms": duration, "chart_png_base64": chart}
    finally:
        try:
            client.stop_code_interpreter_session(codeInterpreterIdentifier=ci, sessionId=sid)
        except Exception:
            pass


def _run_local(code: str, data: dict, timeout_s: int) -> dict:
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
        chart_path = os.path.join(tmp, CHART)
        chart = base64.b64encode(open(chart_path, "rb").read()).decode() if os.path.exists(chart_path) else None
    return {"ok": proc.returncode == 0, "stdout": proc.stdout.strip(), "error": proc.stderr.strip()[-500:],
            "chart_png_base64": chart}
