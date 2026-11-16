"""Modèle factice déterministe pour Strands (LLM_PROVIDER=fake).

Il émet des événements au format Bedrock ConverseStream, comme un vrai modèle, ce qui fait tourner la vraie
boucle d'agent Strands (appel d'outil, résultat, réponse) sans aucun cloud. Utilisé pour les tests et la CI.
"""
from __future__ import annotations

import json
import re
import uuid
from typing import Any

from strands.models import Model

_ORDER = re.compile(r"CMD-\d{6}", re.I)
_CUSTOMER = re.compile(r"\bC\d{3}\b")
_SKU = re.compile(r"\b[A-Z]{3,4}-[A-Z0-9]+\b")


def _last_user_text(messages: list[dict]) -> str:
    for m in reversed(messages):
        if m["role"] == "user":
            texts = [c["text"] for c in m["content"] if "text" in c]
            if texts:
                return " ".join(texts)
    return ""


def _last_tool_result(messages: list[dict]) -> dict | None:
    last = messages[-1] if messages else None
    if last and last["role"] == "user":
        for c in last["content"]:
            if "toolResult" in c:
                return c["toolResult"]
    return None


class FakeOrdersModel(Model):
    def __init__(self) -> None:
        self.config: dict[str, Any] = {"model_id": "fake-orders"}

    def update_config(self, **model_config: Any) -> None:
        self.config.update(model_config)

    def get_config(self) -> Any:
        return self.config

    async def structured_output(self, output_model, prompt, system_prompt=None, **kwargs):
        raise NotImplementedError("Le modèle factice ne gère pas la sortie structurée.")
        yield {}  # pragma: no cover

    def _decide(self, messages: list[dict]) -> tuple[str, Any]:
        result = _last_tool_result(messages)
        if result is not None:
            payload = " ".join(json.dumps(c["json"], ensure_ascii=False) if "json" in c else c.get("text", "")
                               for c in result["content"])
            return "text", f"Voici les informations demandées : {payload}"
        text = _last_user_text(messages)
        order, customer = _ORDER.search(text), _CUSTOMER.search(text)
        if order and customer:
            name = "get_tracking" if re.search(r"suivi|colis|retard|où", text, re.I) else "get_order_status"
            return "tool", (name, {"customer_id": customer.group(), "order_id": order.group().upper()})
        if (sku := _SKU.search(text)) and re.search(r"stock|disponible", text, re.I):
            return "tool", ("check_stock", {"sku": sku.group()})
        if customer:
            return "tool", ("list_orders", {"customer_id": customer.group()})
        return "text", "Pouvez-vous préciser le numéro de commande et le client concerné ?"

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        kind, value = self._decide(messages)
        yield {"messageStart": {"role": "assistant"}}
        if kind == "tool":
            name, args = value
            yield {"contentBlockStart": {"start": {"toolUse": {"name": name, "toolUseId": f"t-{uuid.uuid4().hex[:8]}"}}}}
            yield {"contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps(args)}}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "tool_use"}}
        else:
            yield {"contentBlockDelta": {"delta": {"text": value}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "end_turn"}}
        yield {"metadata": {"usage": {"inputTokens": 50, "outputTokens": 20, "totalTokens": 70},
                            "metrics": {"latencyMs": 1}}}
