"""
In-memory Task store simulating the payer's async prior-auth review queue.

Real PAS: when a payer can't adjudicate a request immediately (e.g. it needs
manual/peer-to-peer review), `$submit` returns a `Task` tracking the
request's processing status instead of a final `ClaimResponse`. The client
polls for that Task to resolve via the `$inquire` operation (payer/pas.py).

This is a POC simulation: a single in-process dict (not durable, not shared
across payer replicas) and a fixed delay (not a real review queue).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from fhir.resources.R4B.claimresponse import ClaimResponse
from fhir.resources.R4B.task import Task

ASYNC_REVIEW_DELAY_SECONDS = 3.0


@dataclass
class PendingTask:
    id: str
    claim_id: str
    status: str = "in-progress"  # Task.status: "in-progress" | "completed"
    claim_response: ClaimResponse | None = None


_TASKS: dict[str, PendingTask] = {}
_TASK_ID_BY_CLAIM_ID: dict[str, str] = {}


def create_task(claim_id: str) -> PendingTask:
    task = PendingTask(id=f"task-{uuid.uuid4().hex[:8]}", claim_id=claim_id)
    _TASKS[task.id] = task
    _TASK_ID_BY_CLAIM_ID[claim_id] = task.id
    return task


def get_task_by_claim_id(claim_id: str) -> PendingTask | None:
    task_id = _TASK_ID_BY_CLAIM_ID.get(claim_id)
    return _TASKS.get(task_id) if task_id else None


def resolve_task(task_id: str, claim_response: ClaimResponse) -> None:
    task = _TASKS.get(task_id)
    if task is None:
        return
    task.status = "completed"
    task.claim_response = claim_response


def build_task_resource(task: PendingTask) -> Task:
    business_status = (
        "Peer-to-peer review complete" if task.status == "completed" else "Pended for peer-to-peer review"
    )
    return Task(
        id=task.id,
        status=task.status,
        intent="order",
        focus={"reference": f"Claim/{task.claim_id}"},
        businessStatus={"text": business_status},
    )
