from shopassist_orchestrator.graph import tool_steps
from shopassist_orchestrator.pii import mask, mask_text


def test_masque_email_telephone_carte():
    text = "Mon numéro est le 06 12 34 56 78, mon e-mail sarah.martin@example.com, carte 4111 1111 1111 1111."
    out = mask_text(text)
    assert "[TELEPHONE]" in out and "[EMAIL]" in out and "[CARTE]" in out
    assert "06 12" not in out and "example.com" not in out and "4111" not in out


def test_ne_masque_pas_les_numeros_de_commande_ni_les_montants():
    assert mask_text("CMD-100002 : 249,00 €, livrée le 12/12/2026") == "CMD-100002 : 249,00 €, livrée le 12/12/2026"


def test_trace_des_outils_masquee_recursivement():
    r = {"tool_calls": [{"name": "update_delivery_contact",
                         "args": {"customer_id": "C001", "phone": "0612345678", "email": "s.m@example.com"},
                         "output": '{"ok": true, "phone": "+33 6 12 34 56 78"}'}]}
    step = tool_steps("orders", r)[0]
    assert step["args"] == {"customer_id": "C001", "phone": "[TELEPHONE]", "email": "[EMAIL]"}
    assert "[TELEPHONE]" in step["output"]
    assert mask({"a": ["x@y.fr", 3]}) == {"a": ["[EMAIL]", 3]}
