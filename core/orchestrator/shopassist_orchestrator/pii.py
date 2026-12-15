"""Masquage des données personnelles dans la trace (module 11.9).

Les outils reçoivent les vraies valeurs ; la trace, renvoyée à la Console, journalisée et exportée vers
l'observabilité, ne contient que des étiquettes. Le masquage est fait avant tout export, pas à l'affichage.
"""
from __future__ import annotations

import re
from typing import Any

PATTERNS = [
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[EMAIL]"),
    (re.compile(r"(?<!\d)(?:\+33\s?|0)[1-9](?:[\s.-]?\d{2}){4}(?!\d)"), "[TELEPHONE]"),
    (re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)"), "[CARTE]"),
    (re.compile(r"\bFR\d{2}(?:\s?[0-9A-Z]{4}){5}\s?[0-9A-Z]{3}\b"), "[IBAN]"),
]


def mask_text(text: str) -> str:
    for pattern, label in PATTERNS:
        text = pattern.sub(label, text)
    return text


def mask(value: Any) -> Any:
    """Masque récursivement les chaînes d'une valeur (dict, liste, texte)."""
    if isinstance(value, str):
        return mask_text(value)
    if isinstance(value, dict):
        return {k: mask(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [mask(v) for v in value]
    return value
