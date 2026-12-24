"""Procurement workflow state machine with enforced transitions and persistence
hooks. The LLM can propose events; only this module mutates workflow state.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Callable


class WorkflowState(str, Enum):
    RECEIVED = "RECEIVED"
    PARSED = "PARSED"
    NEEDS_CLARIFICATION = "NEEDS_CLARIFICATION"
    CONTEXT_READY = "CONTEXT_READY"
    PLANNED = "PLANNED"
    QUOTED = "QUOTED"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"
    EXECUTING = "EXECUTING"
    ORDERED = "ORDERED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    REQUOTE_REQUIRED = "REQUOTE_REQUIRED"
    FAILED = "FAILED"
    ESCALATED = "ESCALATED"
    CANCELLED = "CANCELLED"


class WorkflowEvent(str, Enum):
    PARSE = "parse"
    CLARIFY = "clarify"
    RESOLVE_CONTEXT = "resolve_context"
    PLAN = "plan"
    QUOTE = "quote"
    SUBMIT_FOR_APPROVAL = "submit_for_approval"
    APPROVE = "approve"
    REJECT = "reject"
    EXECUTE = "execute"
    ORDER_CREATED = "order_created"
    QUOTE_INVALIDATED = "quote_invalidated"
    FAIL = "fail"
    ESCALATE = "escalate"
    CANCEL = "cancel"
    EXPIRE = "expire"


_ALLOWED: dict[WorkflowState, set[WorkflowEvent]] = {
    WorkflowState.RECEIVED: {WorkflowEvent.PARSE, WorkflowEvent.FAIL, WorkflowEvent.EXPIRE},
    WorkflowState.PARSED: {
        WorkflowEvent.CLARIFY,
        WorkflowEvent.RESOLVE_CONTEXT,
        WorkflowEvent.FAIL,
        WorkflowEvent.EXPIRE,
    },
    WorkflowState.NEEDS_CLARIFICATION: {
        WorkflowEvent.PARSE,  # user answered; re-parse
        WorkflowEvent.FAIL,
        WorkflowEvent.EXPIRE,
    },
    WorkflowState.CONTEXT_READY: {WorkflowEvent.PLAN, WorkflowEvent.FAIL, WorkflowEvent.EXPIRE},
    WorkflowState.PLANNED: {WorkflowEvent.QUOTE, WorkflowEvent.FAIL, WorkflowEvent.EXPIRE},
    WorkflowState.QUOTED: {
        WorkflowEvent.SUBMIT_FOR_APPROVAL,
        WorkflowEvent.QUOTE_INVALIDATED,
        WorkflowEvent.FAIL,
        WorkflowEvent.EXPIRE,
    },
    WorkflowState.AWAITING_APPROVAL: {
        WorkflowEvent.APPROVE,
        WorkflowEvent.REJECT,
        WorkflowEvent.QUOTE_INVALIDATED,
        WorkflowEvent.FAIL,
        WorkflowEvent.EXPIRE,
    },
    WorkflowState.APPROVED: {WorkflowEvent.EXECUTE, WorkflowEvent.QUOTE_INVALIDATED, WorkflowEvent.FAIL},
    WorkflowState.EXECUTING: {
        WorkflowEvent.ORDER_CREATED,
        WorkflowEvent.FAIL,
    },
    # terminal / resumable
    WorkflowState.ORDERED: {WorkflowEvent.CANCEL},
    WorkflowState.REJECTED: set(),
    WorkflowState.EXPIRED: set(),
    WorkflowState.REQUOTE_REQUIRED: {WorkflowEvent.QUOTE},  # fresh quote restarts approval loop
    WorkflowState.FAILED: set(),
    WorkflowState.ESCALATED: set(),
    WorkflowState.CANCELLED: set(),
}


class TransitionError(ValueError):
    """Raised when an event is not allowed from the current state."""


@dataclass
class WorkflowMachine:
    """In-memory state machine; callers persist (state, history) between steps."""

    workflow_id: str
    state: WorkflowState = WorkflowState.RECEIVED
    history: list[dict] = field(default_factory=list)
    _listeners: list[Callable[[WorkflowState, WorkflowState, WorkflowEvent], None]] = field(
        default_factory=list
    )

    def on_transition(
        self, listener: Callable[[WorkflowState, WorkflowState, WorkflowEvent], None]
    ) -> None:
        self._listeners.append(listener)

    def fire(self, event: WorkflowEvent, *, actor: str = "system", note: str = "") -> WorkflowState:
        allowed = _ALLOWED.get(self.state, set())
        if event not in allowed:
            raise TransitionError(
                f"event {event.value!r} is not allowed from state {self.state.value!r} "
                f"(workflow {self.workflow_id})"
            )
        target = _TARGETS[(self.state, event)]
        self.history.append(
            {
                "event": event.value,
                "from": self.state.value,
                "to": target.value,
                "actor": actor,
                "note": note,
                "at": datetime.now(timezone.utc).isoformat(),
            }
        )
        prev, self.state = self.state, target
        for listener in self._listeners:
            listener(prev, target, event)
        return target

    @property
    def is_terminal(self) -> bool:
        return self.state in {
            WorkflowState.ORDERED,
            WorkflowState.REJECTED,
            WorkflowState.EXPIRED,
            WorkflowState.FAILED,
            WorkflowState.ESCALATED,
            WorkflowState.CANCELLED,
        }


_TARGETS: dict[tuple[WorkflowState, WorkflowEvent], WorkflowState] = {
    (WorkflowState.RECEIVED, WorkflowEvent.PARSE): WorkflowState.PARSED,
    (WorkflowState.RECEIVED, WorkflowEvent.FAIL): WorkflowState.FAILED,
    (WorkflowState.RECEIVED, WorkflowEvent.EXPIRE): WorkflowState.EXPIRED,
    (WorkflowState.PARSED, WorkflowEvent.CLARIFY): WorkflowState.NEEDS_CLARIFICATION,
    (WorkflowState.PARSED, WorkflowEvent.RESOLVE_CONTEXT): WorkflowState.CONTEXT_READY,
    (WorkflowState.PARSED, WorkflowEvent.FAIL): WorkflowState.FAILED,
    (WorkflowState.PARSED, WorkflowEvent.EXPIRE): WorkflowState.EXPIRED,
    (WorkflowState.NEEDS_CLARIFICATION, WorkflowEvent.PARSE): WorkflowState.PARSED,
    (WorkflowState.NEEDS_CLARIFICATION, WorkflowEvent.FAIL): WorkflowState.FAILED,
    (WorkflowState.NEEDS_CLARIFICATION, WorkflowEvent.EXPIRE): WorkflowState.EXPIRED,
    (WorkflowState.CONTEXT_READY, WorkflowEvent.PLAN): WorkflowState.PLANNED,
    (WorkflowState.CONTEXT_READY, WorkflowEvent.FAIL): WorkflowState.FAILED,
    (WorkflowState.CONTEXT_READY, WorkflowEvent.EXPIRE): WorkflowState.EXPIRED,
    (WorkflowState.PLANNED, WorkflowEvent.QUOTE): WorkflowState.QUOTED,
    (WorkflowState.PLANNED, WorkflowEvent.FAIL): WorkflowState.FAILED,
    (WorkflowState.PLANNED, WorkflowEvent.EXPIRE): WorkflowState.EXPIRED,
    (WorkflowState.QUOTED, WorkflowEvent.SUBMIT_FOR_APPROVAL): WorkflowState.AWAITING_APPROVAL,
    (WorkflowState.QUOTED, WorkflowEvent.QUOTE_INVALIDATED): WorkflowState.REQUOTE_REQUIRED,
    (WorkflowState.QUOTED, WorkflowEvent.FAIL): WorkflowState.FAILED,
    (WorkflowState.QUOTED, WorkflowEvent.EXPIRE): WorkflowState.EXPIRED,
    (WorkflowState.AWAITING_APPROVAL, WorkflowEvent.APPROVE): WorkflowState.APPROVED,
    (WorkflowState.AWAITING_APPROVAL, WorkflowEvent.REJECT): WorkflowState.REJECTED,
    (WorkflowState.AWAITING_APPROVAL, WorkflowEvent.QUOTE_INVALIDATED): WorkflowState.REQUOTE_REQUIRED,
    (WorkflowState.AWAITING_APPROVAL, WorkflowEvent.FAIL): WorkflowState.FAILED,
    (WorkflowState.AWAITING_APPROVAL, WorkflowEvent.EXPIRE): WorkflowState.EXPIRED,
    (WorkflowState.APPROVED, WorkflowEvent.EXECUTE): WorkflowState.EXECUTING,
    (WorkflowState.APPROVED, WorkflowEvent.QUOTE_INVALIDATED): WorkflowState.REQUOTE_REQUIRED,
    (WorkflowState.APPROVED, WorkflowEvent.FAIL): WorkflowState.FAILED,
    (WorkflowState.EXECUTING, WorkflowEvent.ORDER_CREATED): WorkflowState.ORDERED,
    (WorkflowState.EXECUTING, WorkflowEvent.FAIL): WorkflowState.FAILED,
    (WorkflowState.ORDERED, WorkflowEvent.CANCEL): WorkflowState.CANCELLED,
    (WorkflowState.REQUOTE_REQUIRED, WorkflowEvent.QUOTE): WorkflowState.QUOTED,
}
