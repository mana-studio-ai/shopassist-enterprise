"""Données fictives de la marketplace ShopAssist (remplacées par de vraies bases en production)."""
from __future__ import annotations

CUSTOMERS: dict[str, dict] = {
    "C001": {"name": "Sarah Martin", "email": "sarah.martin@example.com", "tier": "premium"},
    "C002": {"name": "Karim Benali", "email": "karim.benali@example.com", "tier": "standard"},
    "C003": {"name": "Léa Dubois", "email": "lea.dubois@example.com", "tier": "standard"},
    "C004": {"name": "Thomas Leroy", "email": "thomas.leroy@example.com", "tier": "premium"},
}

PRODUCTS: dict[str, dict] = {
    "CASQ-200": {"name": "Casque audio sans fil", "price": 89.90, "stock": 42},
    "MONT-10": {"name": "Montre connectée", "price": 199.00, "stock": 7},
    "BRAC-CUIR": {"name": "Bracelet cuir", "price": 50.00, "stock": 0},
    "COQ-PH": {"name": "Coque de téléphone", "price": 19.50, "stock": 120},
    "CAB-USBC": {"name": "Câble USB-C", "price": 15.00, "stock": 300},
    "ENC-BT": {"name": "Enceinte Bluetooth", "price": 59.00, "stock": 18},
}


def _order(customer_id, status, total, items, date, carrier=None, tracking=None,
           promised=None, delivered=None) -> dict:
    return {
        "customer_id": customer_id, "status": status, "total": total, "items": items,
        "date": date, "carrier": carrier, "tracking": tracking,
        "promised_date": promised, "delivered_date": delivered,
    }


ORDERS: dict[str, dict] = {
    # Commandes historiques de la formation 1 (continuité du fil rouge)
    "CMD-100001": _order("C001", "livrée", 89.90, ["CASQ-200"], "2026-09-20",
                         "Colissimo", "6A12345678901", "2026-09-24", "2026-09-23"),
    "CMD-100002": _order("C001", "expédiée", 249.00, ["MONT-10", "BRAC-CUIR"], "2026-10-05",
                         "Chronopost", "XY987654321FR", "2026-10-08", None),
    "CMD-100003": _order("C002", "en préparation", 34.50, ["COQ-PH", "CAB-USBC"], "2026-10-10"),
}

# Commandes supplémentaires pour les rapports de l'agent Analyste (retards par transporteur)
_EXTRA = [
    ("C002", "livrée", 59.00, ["ENC-BT"], "2026-10-02", "DPD", "2026-10-06", "2026-10-13"),
    ("C003", "livrée", 89.90, ["CASQ-200"], "2026-10-03", "Colissimo", "2026-10-07", "2026-10-07"),
    ("C003", "livrée", 15.00, ["CAB-USBC"], "2026-10-04", "Colissimo", "2026-10-08", "2026-10-15"),
    ("C004", "livrée", 199.00, ["MONT-10"], "2026-10-04", "Chronopost", "2026-10-06", "2026-10-06"),
    ("C004", "livrée", 19.50, ["COQ-PH"], "2026-10-06", "DPD", "2026-10-10", "2026-10-17"),
    ("C001", "livrée", 59.00, ["ENC-BT"], "2026-10-07", "Chronopost", "2026-10-09", "2026-10-14"),
    ("C002", "livrée", 89.90, ["CASQ-200"], "2026-10-08", "DPD", "2026-10-12", "2026-10-20"),
    ("C003", "livrée", 34.50, ["COQ-PH", "CAB-USBC"], "2026-10-09", "Colissimo", "2026-10-13", "2026-10-13"),
    ("C004", "livrée", 59.00, ["ENC-BT"], "2026-10-10", "DPD", "2026-10-14", "2026-10-22"),
    ("C003", "livrée", 199.00, ["MONT-10"], "2026-10-11", "Chronopost", "2026-10-13", "2026-10-18"),
    ("C002", "livrée", 15.00, ["CAB-USBC"], "2026-10-12", "Colissimo", "2026-10-16", "2026-10-23"),
    ("C001", "livrée", 19.50, ["COQ-PH"], "2026-10-13", "DPD", "2026-10-17", "2026-10-25"),
    ("C004", "livrée", 89.90, ["CASQ-200"], "2026-10-14", "Colissimo", "2026-10-18", "2026-10-24"),
    ("C003", "livrée", 59.00, ["ENC-BT"], "2026-10-15", "Chronopost", "2026-10-17", "2026-10-21"),
    ("C002", "livrée", 34.50, ["COQ-PH", "CAB-USBC"], "2026-10-16", "DPD", "2026-10-20", "2026-10-28"),
    ("C004", "livrée", 15.00, ["CAB-USBC"], "2026-10-17", "Colissimo", "2026-10-21", "2026-10-21"),
]
for i, (cid, st, tot, items, d, car, prom, deliv) in enumerate(_EXTRA, start=100004):
    ORDERS[f"CMD-{i}"] = _order(cid, st, tot, items, d, car, f"TRK{i}", prom, deliv)

TRACKING_EVENTS: dict[str, list[str]] = {
    "6A12345678901": ["2026-09-21 Pris en charge", "2026-09-22 En transit", "2026-09-23 Livré"],
    "XY987654321FR": ["2026-10-06 Pris en charge", "2026-10-07 Retard : incident de tri",
                      "2026-10-09 En transit vers l'agence de livraison"],
}

REFUNDS: list[dict] = []          # remboursements effectués
DELIVERY_PREFERENCES: dict[str, dict] = {}   # préférences de livraison par client
