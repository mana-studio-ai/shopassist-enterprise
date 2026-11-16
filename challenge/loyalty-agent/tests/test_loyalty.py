from loyalty_agent.logic import grant_gesture, handle


def test_plafond():
    assert grant_gesture("C001", 15)["status"] == "granted"
    assert grant_gesture("C001", 50)["status"] == "needs_approval"
    assert grant_gesture("C001", 50, approved=True)["status"] == "granted"


def test_texte():
    assert "1840 points" in handle("Combien ai-je de points ?", "C001")
    assert "dépasse le plafond" in handle("Je veux un geste de 50 euros", "C001")
