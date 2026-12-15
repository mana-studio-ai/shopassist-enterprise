"""Canary de l'API (module 15.5) : une part fixe des conversations va à la nouvelle version, toujours la même."""
from shopassist_api.main import canary_target


def test_sans_canary(monkeypatch):
    monkeypatch.delenv("CANARY_TARGET", raising=False)
    monkeypatch.setenv("CANARY_PERCENT", "10")
    assert canary_target("t-1") is None


def test_part_du_trafic_et_stabilite(monkeypatch):
    monkeypatch.setenv("CANARY_TARGET", "staging")
    monkeypatch.setenv("CANARY_PERCENT", "10")
    picks = [canary_target(f"t-{i}") for i in range(2000)]
    share = sum(p == "staging" for p in picks) / len(picks)
    assert 0.07 < share < 0.13
    assert canary_target("t-42") == canary_target("t-42")      # une conversation ne change pas de version


def test_rollback(monkeypatch):
    monkeypatch.setenv("CANARY_TARGET", "staging")
    monkeypatch.setenv("CANARY_PERCENT", "0")
    assert canary_target("t-1") is None
