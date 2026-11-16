from analyst_agent.agent import build_graph
from analyst_agent.sandbox import run_code


def test_rapport_retards_par_transporteur():
    out = build_graph().invoke({"request": "Rapport des retards de livraison par transporteur"})
    assert "| DPD |" in out["report"] and "Retard moyen" in out["report"]


def test_bac_a_sable_sans_reseau():
    r = run_code("import socket\nsocket.create_connection(('example.com', 80))", {})
    assert not r["ok"] and "Accès réseau interdit" in r["error"]


def test_bac_a_sable_limite_de_temps():
    r = run_code("while True:\n    pass", {}, timeout_s=1)
    assert not r["ok"] and "Temps d'exécution dépassé" in r["error"]


def test_bac_a_sable_sans_variables_d_environnement():
    r = run_code("import os\nprint(len(os.environ))", {})
    assert r["ok"] and int(r["stdout"]) <= 2
