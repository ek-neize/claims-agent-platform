"""Who is calling.

The caller comes from the authenticated request context (locally: a user ID we trust;
in AWS: the agent runtime, which receives it from a verified login). It is NEVER taken
from model output: in this design the model does not call tools at all; workflow code does.

Role and queues are always looked up from the user directory, never accepted from the request.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Caller:
    user_id: str
    role: str
    queues: tuple[str, ...]


def load_caller(user_id: str, repo=None) -> Caller | None:
    if repo is None:
        from .repository import FileRepository
        repo = FileRepository()
    u = repo.get_user(user_id) if isinstance(user_id, str) else None
    if not u:
        return None
    return Caller(u["user_id"], u["role"], tuple(u["queues"]))
