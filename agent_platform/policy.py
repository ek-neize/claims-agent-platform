"""Deterministic policy-version selection. The model is never asked to do this."""
from __future__ import annotations

import json
from datetime import date

from .config import DATA_DIR


def _plans() -> list[dict]:
    return json.loads((DATA_DIR / "plans.json").read_text())


def resolve_version(plan_id: str, service_date: str | None) -> dict | None:
    """Return the plan version in force on the date of service (inclusive bounds), or None.

    None means: no service date, unknown plan, or no version covers that date.
    The caller must escalate rather than guess.
    """
    if not service_date:
        return None
    try:
        d = date.fromisoformat(service_date)
    except ValueError:
        return None
    for plan in _plans():
        if plan["plan_id"] != plan_id:
            continue
        for v in plan["versions"]:
            start = date.fromisoformat(v["effective_from"])
            end = date.fromisoformat(v["effective_to"]) if v["effective_to"] else date.max
            if start <= d <= end:
                return {"plan_id": plan_id, **v}
    return None
