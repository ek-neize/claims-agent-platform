"""Who is calling.

The caller comes from the authenticated request context (locally: a user ID we trust;
in AWS: a verified token). It is NEVER taken from model output or tool arguments the
model can write, so the model cannot claim to be someone else.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

from .config import DATA_DIR


@dataclass(frozen=True)
class Caller:
    user_id: str
    role: str
    queues: tuple[str, ...]


def load_caller(user_id: str) -> Caller | None:
    users = json.loads((DATA_DIR / "users.json").read_text())
    for u in users:
        if u["user_id"] == user_id:
            return Caller(u["user_id"], u["role"], tuple(u["queues"]))
    return None
