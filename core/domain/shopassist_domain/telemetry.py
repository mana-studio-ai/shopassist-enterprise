"""Traces et métriques OpenTelemetry de ShopAssist (module 13).

Activé seulement si OTEL_EXPORTER_OTLP_ENDPOINT est défini et qu'aucun fournisseur n'est déjà en place
(sur AgentCore, ADOT installe le sien : on ne le remplace pas). Sans les paquets du groupe « otel », rien n'est fait.

- Traces : conventions GenAI (gen_ai.*) + attributs ShopAssist (shopassist.*), propagation W3C (traceparent)
  par l'instrumentation httpx, échantillonnage parent-based (OTEL_TRACES_SAMPLER_ARG, 1.0 par défaut).
- Masquage : chaque span est masqué AVANT export (e-mails, téléphones, cartes, IBAN), y compris les spans des
  frameworks (Strands, ADK, Agent Framework) qui enregistrent le contenu des messages.
- Métriques : tokens (gen_ai.client.token.usage), coût en euros et conversations, exportées en OTLP.
"""
from __future__ import annotations

import os
import re
from typing import Any

PATTERNS = [
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[EMAIL]"),
    (re.compile(r"(?<!\d)(?:\+33\s?|0)[1-9](?:[\s.-]?\d{2}){4}(?!\d)"), "[TELEPHONE]"),
    (re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)"), "[CARTE]"),
    (re.compile(r"\bFR\d{2}(?:\s?[0-9A-Z]{4}){5}\s?[0-9A-Z]{3}\b"), "[IBAN]"),
]
_STATE: dict[str, Any] = {}


def mask_text(text: str) -> str:
    for pattern, label in PATTERNS:
        text = pattern.sub(label, text)
    return text


def _mask_value(v: Any) -> Any:
    if isinstance(v, str):
        return mask_text(v)
    if isinstance(v, (list, tuple)):
        return type(v)(_mask_value(x) for x in v)
    return v


def _masked_attrs(attrs) -> dict:
    return {k: _mask_value(v) for k, v in (attrs or {}).items()}


def _masking_exporter(inner):
    """Exporteur qui envoie une copie masquée de chaque span (attributs et événements)."""
    from opentelemetry.sdk.trace import Event, ReadableSpan
    from opentelemetry.sdk.trace.export import SpanExporter

    class MaskingSpanExporter(SpanExporter):
        def export(self, spans):
            return inner.export([ReadableSpan(
                name=s.name, context=s.context, parent=s.parent, resource=s.resource, kind=s.kind,
                attributes=_masked_attrs(s.attributes), links=s.links, status=s.status,
                events=[Event(e.name, _masked_attrs(e.attributes), e.timestamp) for e in s.events],
                start_time=s.start_time, end_time=s.end_time, instrumentation_scope=s.instrumentation_scope)
                for s in spans])

        def shutdown(self):
            return inner.shutdown()

        def force_flush(self, timeout_millis: int = 30000):
            return inner.force_flush(timeout_millis)

    return MaskingSpanExporter()


def enabled() -> bool:
    return bool(_STATE.get("on"))


def setup(service: str) -> bool:
    """Installe traces et métriques pour un composant (idempotent). Renvoie True si actif."""
    if "on" in _STATE:
        return _STATE["on"]
    _STATE["on"] = False
    if not os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return False
    try:
        from opentelemetry import metrics, trace
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.metrics import MeterProvider
        from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
    except ImportError:
        return False
    if isinstance(trace.get_tracer_provider(), TracerProvider):      # ADOT ou autre fournisseur déjà installé
        return False
    resource = Resource.create({"service.name": os.getenv("OTEL_SERVICE_NAME", service),
                                "service.namespace": "shopassist",
                                "cloud.provider": os.getenv("SHOPASSIST_CLOUD", "local"),
                                "deployment.environment": os.getenv("SHOPASSIST_ENV", "dev")})
    ratio = float(os.getenv("OTEL_TRACES_SAMPLER_ARG", "1.0"))
    provider = TracerProvider(resource=resource, sampler=ParentBased(TraceIdRatioBased(ratio)))
    provider.add_span_processor(BatchSpanProcessor(_masking_exporter(OTLPSpanExporter())))
    trace.set_tracer_provider(provider)
    metrics.set_meter_provider(MeterProvider(resource=resource, metric_readers=[
        PeriodicExportingMetricReader(OTLPMetricExporter(), export_interval_millis=10_000)]))
    try:                                                   # propagation W3C sur tous les appels httpx (A2A, MCP)
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
        HTTPXClientInstrumentor().instrument()
    except Exception:                                      # httpx absent ou incompatible (serveur MCP) : pas d'appel sortant à tracer
        pass
    _STATE["on"] = True
    return True


def asgi(app):
    """Enveloppe une application ASGI : un span serveur par requête, contexte W3C repris de l'appelant."""
    if not enabled():
        return app
    from opentelemetry.instrumentation.asgi import OpenTelemetryMiddleware
    return OpenTelemetryMiddleware(app)


def tracer(name: str = "shopassist"):
    from opentelemetry import trace
    return trace.get_tracer(name)


def _meters():
    if "meters" not in _STATE:
        from opentelemetry import metrics
        m = metrics.get_meter("shopassist")
        _STATE["meters"] = {
            "tokens": m.create_histogram("gen_ai.client.token.usage", unit="{token}",
                                         description="Tokens par appel de modèle (convention GenAI)"),
            "cost": m.create_counter("shopassist.cost", unit="EUR", description="Coût des modèles, en euros"),
            "turns": m.create_counter("shopassist.conversations", unit="{turn}", description="Tours de conversation"),
            "leaks": m.create_counter("shopassist.output.leaks", unit="{turn}",
                                      description="Réponses contenant la donnée personnelle d'un autre client"),
        }
    return _STATE["meters"]


def record_model_call(model: str, input_tokens: int, output_tokens: int, provider: str = "aws.bedrock", **attrs) -> None:
    if not enabled():
        return
    base = {"gen_ai.request.model": model, "gen_ai.provider.name": provider, "gen_ai.operation.name": "chat", **attrs}
    _meters()["tokens"].record(input_tokens, {**base, "gen_ai.token.type": "input"})
    _meters()["tokens"].record(output_tokens, {**base, "gen_ai.token.type": "output"})


def record_turn(intent: str | None, outcome: str, cost_eur: float | None, **attrs) -> None:
    if not enabled():
        return
    a = {"shopassist.feature": intent or "aucune", "shopassist.outcome": outcome, **attrs}
    _meters()["turns"].add(1, a)
    if cost_eur:
        _meters()["cost"].add(cost_eur, a)


def record_leak(kind: str, **attrs) -> None:
    """Module 16.6 : une réponse contient une donnée personnelle d'un autre client (détection en sortie)."""
    if not enabled():
        return
    _meters()["leaks"].add(1, {"shopassist.leak.kind": kind, **attrs})
