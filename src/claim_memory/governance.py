"""Code-enforced human control and approval gating.

Enforces two hard invariants from the operating rules:
1. The system may draft and recommend, NEVER send an external message without
   an explicit, recorded human approval (reviewer_id + timestamp).
2. Coverage, payment, and denial decisions are strictly prohibited from
   automated execution; they may only be queued as recommendations for a
   licensed human adjuster.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Literal
import uuid


class HumanApprovalRequiredError(PermissionError):
    """Raised when code attempts to dispatch an action without human approval."""


class ProhibitedAutomatedDecisionError(PermissionError):
    """Raised when code attempts to automate coverage, payment, or denial."""


ActionKind = Literal[
    "family_outreach_draft",
    "status_letter_draft",
    "third_adjuster_notice_draft",
    "coverage_decision",
    "payment_release",
    "denial_letter",
]

PROHIBITED_AUTO_KINDS: frozenset[str] = frozenset(
    {"coverage_decision", "payment_release", "denial_letter"}
)


@dataclass
class DraftAction:
    action_id: str
    claim_no: str
    kind: ActionKind
    channel: Literal["phone_script", "email_draft", "letter_draft", "internal_escalation"]
    recipient: str
    subject: str
    body: str
    evidence_ids: list[str]
    status: Literal["PENDING_HUMAN_APPROVAL", "APPROVED_BY_HUMAN", "REJECTED", "DISPATCHED"] = (
        "PENDING_HUMAN_APPROVAL"
    )
    approved_by: str | None = None
    approved_at: str | None = None
    rejection_reason: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


class HumanApprovalGate:
    """State machine enforcing human-in-the-loop approval before any external action."""

    def __init__(self) -> None:
        self._actions: dict[str, DraftAction] = {}
        self.audit_log: list[dict] = []

    def queue_draft(
        self,
        *,
        claim_no: str,
        kind: ActionKind,
        channel: Literal["phone_script", "email_draft", "letter_draft", "internal_escalation"],
        recipient: str,
        subject: str,
        body: str,
        evidence_ids: list[str],
    ) -> DraftAction:
        if not evidence_ids:
            raise ValueError("Every draft action must cite at least one source record ID.")
        action = DraftAction(
            action_id=f"ACT-{uuid.uuid4().hex[:8].upper()}",
            claim_no=claim_no,
            kind=kind,
            channel=channel,
            recipient=recipient,
            subject=subject,
            body=body,
            evidence_ids=list(dict.fromkeys(evidence_ids)),
            status="PENDING_HUMAN_APPROVAL",
        )
        self._actions[action.action_id] = action
        self.audit_log.append(
            {
                "event": "QUEUED",
                "action_id": action.action_id,
                "claim_no": claim_no,
                "kind": kind,
                "at": datetime.now(timezone.utc).isoformat(),
            }
        )
        return action

    def approve(self, action_id: str, *, reviewer_id: str) -> DraftAction:
        if not reviewer_id or not reviewer_id.strip():
            raise ValueError("reviewer_id must be a non-empty human identifier.")
        if reviewer_id.lower().startswith(("bot", "ai", "auto", "system", "llm")):
            raise HumanApprovalRequiredError(
                f"Automated actor {reviewer_id!r} cannot approve human-gated actions."
            )
        action = self._actions[action_id]
        action.status = "APPROVED_BY_HUMAN"
        action.approved_by = reviewer_id.strip()
        action.approved_at = datetime.now(timezone.utc).isoformat()
        self.audit_log.append(
            {
                "event": "APPROVED",
                "action_id": action_id,
                "reviewer_id": action.approved_by,
                "at": action.approved_at,
            }
        )
        return action

    def reject(self, action_id: str, *, reviewer_id: str, reason: str) -> DraftAction:
        action = self._actions[action_id]
        action.status = "REJECTED"
        action.approved_by = reviewer_id.strip()
        action.approved_at = datetime.now(timezone.utc).isoformat()
        action.rejection_reason = reason
        return action

    def dispatch(self, action_id: str) -> DraftAction:
        """Dispatch an approved outreach draft. Never executes coverage/payment/denial."""
        action = self._actions[action_id]
        if action.kind in PROHIBITED_AUTO_KINDS:
            raise ProhibitedAutomatedDecisionError(
                f"Action {action.action_id} ({action.kind}) cannot be executed automatically; "
                "a licensed human must enter coverage, payment, and denial decisions."
            )
        if action.status != "APPROVED_BY_HUMAN" or not action.approved_by:
            raise HumanApprovalRequiredError(
                f"Action {action.action_id} is {action.status}; human approval is required before dispatch."
            )
        action.status = "DISPATCHED"
        self.audit_log.append(
            {
                "event": "DISPATCHED",
                "action_id": action_id,
                "approved_by": action.approved_by,
                "at": datetime.now(timezone.utc).isoformat(),
            }
        )
        return action

    def list_actions(self) -> list[DraftAction]:
        return list(self._actions.values())
