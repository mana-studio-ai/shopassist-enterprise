"""Lanceur instrumenté : python -m shopassist_domain.otel <module> (module 13.2).

Installe traces et métriques (telemetry.setup), enveloppe l'application passée à uvicorn.run dans le middleware
ASGI d'OpenTelemetry, puis exécute le module comme `python -m <module>`. Le code des agents ne change pas :
leurs frameworks (Strands, ADK, Agent Framework) émettent leurs propres spans gen_ai.* vers le fournisseur global.
"""
from __future__ import annotations

import os
import runpy
import sys

from . import telemetry

if __name__ == "__main__":
    module = sys.argv[1]
    sys.argv = [module, *sys.argv[2:]]
    telemetry.setup(os.getenv("OTEL_SERVICE_NAME", module.split(".")[0]))
    import uvicorn
    _run = uvicorn.run

    def run(app, *args, **kwargs):
        return _run(telemetry.asgi(app) if not isinstance(app, str) else app, *args, **kwargs)

    uvicorn.run = run
    runpy.run_module(module, run_name="__main__", alter_sys=True)
