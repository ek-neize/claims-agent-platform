"""The workflow's view of the tools. Two interchangeable implementations:

    LocalToolset    calls the Python functions directly (development, tests, offline eval)
    GatewayToolset  calls the same tools through AgentCore Gateway -> Lambda -> DynamoDB

Both take a Caller and return the same dicts, so the graph doesn't know or care which is used.
The caller's identity comes from the workflow (the verified login), never from the model.
"""
from __future__ import annotations

from .identity import Caller
from .repository import FileTaskStore
from . import tools as local_tools


class LocalToolset:
    def __init__(self, store=None, repo=None):
        self.store = store or FileTaskStore()
        self.repo = repo

    def get_case(self, caller: Caller, claim_id: str) -> dict:
        return local_tools.get_case(caller, claim_id, repo=self.repo)

    def list_case_documents(self, caller: Caller, claim_id: str) -> dict:
        return local_tools.list_case_documents(caller, claim_id, repo=self.repo)

    def get_review_task(self, caller: Caller, claim_id: str, idempotency_key: str) -> dict:
        return local_tools.get_review_task(caller, claim_id, idempotency_key, store=self.store, repo=self.repo)

    def create_review_task(self, caller: Caller, claim_id: str, draft: dict, idempotency_key: str) -> dict:
        return local_tools.create_review_task(caller, claim_id, draft, idempotency_key,
                                              store=self.store, repo=self.repo)


    # --- appeals ---
    def get_appeal(self, caller: Caller, appeal_id: str | None = None, claim_id: str | None = None) -> dict:
        return local_tools.get_appeal(caller, appeal_id, repo=self.repo, claim_id=claim_id)

    def get_appeal_review_task(self, caller: Caller, appeal_id: str, idempotency_key: str) -> dict:
        return local_tools.get_appeal_review_task(caller, appeal_id, idempotency_key, store=self.store, repo=self.repo)

    def create_appeal_review_task(self, caller: Caller, appeal_id: str, draft: dict, idempotency_key: str) -> dict:
        return local_tools.create_appeal_review_task(caller, appeal_id, draft, idempotency_key,
                                                     store=self.store, repo=self.repo)


class GatewayToolset:
    def __init__(self, client=None):
        if client is None:
            from .gateway_client import GatewayClient
            client = GatewayClient.from_env_or_state()
        self.client = client

    def get_case(self, caller: Caller, claim_id: str) -> dict:
        return self.client.call("get_case", caller_user_id=caller.user_id, claim_id=claim_id)

    def list_case_documents(self, caller: Caller, claim_id: str) -> dict:
        return self.client.call("list_case_documents", caller_user_id=caller.user_id, claim_id=claim_id)

    def get_review_task(self, caller: Caller, claim_id: str, idempotency_key: str) -> dict:
        return self.client.call("get_review_task", caller_user_id=caller.user_id, claim_id=claim_id,
                                idempotency_key=idempotency_key)

    def create_review_task(self, caller: Caller, claim_id: str, draft: dict, idempotency_key: str) -> dict:
        return self.client.call("create_review_task", caller_user_id=caller.user_id, claim_id=claim_id,
                                idempotency_key=idempotency_key, draft=draft)

    # --- appeals ---
    def get_appeal(self, caller: Caller, appeal_id: str | None = None, claim_id: str | None = None) -> dict:
        args = {"appeal_id": appeal_id} if appeal_id else {"claim_id": claim_id}
        return self.client.call("get_appeal", caller_user_id=caller.user_id, **args)

    def get_appeal_review_task(self, caller: Caller, appeal_id: str, idempotency_key: str) -> dict:
        return self.client.call("get_appeal_review_task", caller_user_id=caller.user_id, appeal_id=appeal_id,
                                idempotency_key=idempotency_key)

    def create_appeal_review_task(self, caller: Caller, appeal_id: str, draft: dict, idempotency_key: str) -> dict:
        return self.client.call("create_appeal_review_task", caller_user_id=caller.user_id, appeal_id=appeal_id,
                                idempotency_key=idempotency_key, draft=draft)
