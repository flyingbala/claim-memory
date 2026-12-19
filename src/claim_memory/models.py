"""Typed data models for Claim Memory."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import date
from typing import Any, Literal


@dataclass
class ClaimMaster:
    claim_no: str
    policyholder: str
    address: str
    loss_type: str
    date_opened: date
    export_proof_of_claim_date: date | None
    status: str
    adjuster: str
    dwelling_limit: float
    contents_limit: float
    living_expense_limit: float


@dataclass
class TimelineEvent:
    record_id: str
    source_type: Literal["note", "email", "call", "document", "payment", "export"]
    event_date: date
    timestamp: str
    actor: str
    summary: str
    raw_text: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class SecurityAlert:
    record_id: str
    claim_no: str
    pattern_matched: str
    excerpt: str
    action_taken: str = "STRIPPED_BEFORE_ANALYSIS"


@dataclass
class PromiseRecord:
    claim_no: str
    record_id: str
    promised_on: date
    promised_by: str
    due_date: date | None
    description: str
    status: Literal["KEPT", "BROKEN", "OPEN", "UNRECORDED_VERBAL_CLAIM"]
    evidence_ids: list[str] = field(default_factory=list)


@dataclass
class DeadlineFinding:
    rule_number: int
    rule_name: str
    claim_no: str
    trigger_date: date
    due_date: date | None
    status: Literal["MISSED", "DUE_TODAY", "UPCOMING", "MET", "VIOLATION"]
    days_overdue: int  # positive if missed, 0 if due today, negative if upcoming
    explanation: str
    evidence_ids: list[str] = field(default_factory=list)


@dataclass
class SystemConflict:
    claim_no: str
    conflict_type: str
    description: str
    evidence_ids: list[str] = field(default_factory=list)


@dataclass
class ClaimAnalysis:
    claim: ClaimMaster
    as_of: date
    effective_proof_of_claim_date: date | None
    effective_poc_source_id: str | None
    timeline: list[TimelineEvent]
    adjuster_history: list[str]
    promises: list[PromiseRecord]
    deadlines: list[DeadlineFinding]
    conflicts: list[SystemConflict]
    security_alerts: list[SecurityAlert]
    harm_flags: list[tuple[str, str]]  # (flag_label, record_id)
    accessibility_note: str | None
    urgency_score: float = 0.0
    urgency_tier: str = "ROUTINE"
    call_reason: str = ""
    stake_summary: str = ""
    proving_record_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
