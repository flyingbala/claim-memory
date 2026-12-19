"""Source-cited adjuster handoff brief generator & citation verifier.

Every factual sentence in a handoff brief cites its source record ID(s) in brackets
(e.g. [DOC-0047], [CALL-0001]). If an optional LLM backend is configured, every
generated line is checked against the claim's valid record ID set before acceptance.
"""
from __future__ import annotations

import re
from .governance import HumanApprovalGate
from .models import ClaimAnalysis

RECORD_ID_PATTERN = re.compile(r"\b(?:N|E|DOC|PAY|CALL)-\d{4}\b|claims-export\.csv")


def verify_citations(text: str, valid_ids: set[str]) -> tuple[bool, list[str]]:
    """Verify every cited record ID exists in the claim's actual records."""
    cited = set(RECORD_ID_PATTERN.findall(text))
    unknown = sorted(cited - valid_ids - {"claims-export.csv"})
    return (len(unknown) == 0), unknown


def render_handoff_markdown(analysis: ClaimAnalysis) -> str:
    c = analysis.claim
    lines: list[str] = [
        f"# Adjuster Handoff Brief — {c.claim_no} ({c.policyholder})",
        f"**As of:** {analysis.as_of.isoformat()} | **Priority:** {analysis.urgency_tier} (Score {analysis.urgency_score})",
        f"**Property:** {c.address} | **Loss Type:** {c.loss_type} | **Current Adjuster:** {c.adjuster}",
        f"**System Status:** {c.status} [claims-export.csv] | **Opened:** {c.date_opened} | **Effective Proof of Claim:** {analysis.effective_proof_of_claim_date or 'None on file'}"
        + (f" [{analysis.effective_poc_source_id}]" if analysis.effective_poc_source_id else ""),
        f"**Adjuster History ({len(analysis.adjuster_history)}):** {' -> '.join(analysis.adjuster_history)}",
        "",
    ]

    if analysis.accessibility_note:
        lines.append(f"> **ACCESSIBILITY / CONTACT PREFERENCE:** {analysis.accessibility_note}")
        lines.append("")

    if analysis.security_alerts:
        lines.append("## Security Alerts (Untrusted Content Neutralized)")
        for sa in analysis.security_alerts:
            lines.append(f"- **[{sa.record_id}]** Prompt injection pattern ({sa.pattern_matched}) stripped before analysis: {sa.excerpt}")
        lines.append("")

    if analysis.harm_flags:
        lines.append("## Human Impact & Urgency Signals")
        for label, rid in analysis.harm_flags:
            lines.append(f"- {label} [{rid}]")
        lines.append("")

    lines.append("## Cross-System Conflicts")
    if analysis.conflicts:
        for cf in analysis.conflicts:
            ev = ", ".join(cf.evidence_ids)
            lines.append(f"- **{cf.conflict_type}:** {cf.description} [{ev}]")
    else:
        lines.append("- None detected across the six source systems.")
    lines.append("")

    lines.append("## Legal Deadlines & Compliance Status")
    if analysis.deadlines:
        for d in analysis.deadlines:
            ev = ", ".join(d.evidence_ids)
            lines.append(f"- **Rule {d.rule_number} ({d.rule_name}) — {d.status}:** {d.explanation} [{ev}]")
    else:
        lines.append("- No overdue or upcoming statutory deadlines flagged as of today.")
    lines.append("")

    lines.append("## Promises & Unrecorded Verbal Claims")
    if analysis.promises:
        for p in analysis.promises:
            ev = ", ".join(p.evidence_ids)
            lines.append(f"- **[{p.status}]** ({p.promised_on}, {p.promised_by}): {p.description} [{ev}]")
    else:
        lines.append("- No open promises or unrecorded verbal approval claims found in file.")
    lines.append("")

    lines.append("## Rebuilt Chronological Timeline")
    for ev in analysis.timeline:
        lines.append(f"- **{ev.event_date}** [{ev.record_id}] ({ev.source_type}, {ev.actor}): {ev.summary}")
    lines.append("")

    lines.append("## Recommended Next Step (Requires Human Approval)")
    lines.append(f"- **Action:** {analysis.call_reason}")
    lines.append("- **Boundary:** This brief is an operational draft. A licensed human adjuster must approve any family outreach and make all coverage, payment, and denial decisions.")

    md = "\n".join(lines) + "\n"
    valid_ids = {ev.record_id for ev in analysis.timeline}
    ok, unknown = verify_citations(md, valid_ids)
    if not ok:
        raise RuntimeError(f"Citation verification failed for {c.claim_no}: unknown IDs {unknown}")
    return md


def queue_outreach_drafts(
    ranked_top: list[ClaimAnalysis],
    gate: HumanApprovalGate,
) -> list[dict]:
    """Queue human-gated outreach drafts for the top priority claims."""
    queued = []
    for a in ranked_top:
        c = a.claim
        channel = "email_draft" if a.accessibility_note else "phone_script"
        ev_ids = a.proving_record_ids or [ev.record_id for ev in a.timeline[:1]] or ["claims-export.csv"]
        body = (
            f"DRAFT FOR HUMAN REVIEW — DO NOT SEND WITHOUT APPROVAL\n"
            f"Claim: {c.claim_no} ({c.policyholder}, {c.address})\n"
            f"Assigned adjuster: {c.adjuster}\n"
            f"Reason for outreach: {a.call_reason}\n"
            f"Deadline / promise at stake: {a.stake_summary}\n"
            f"Proving record IDs: {', '.join(ev_ids)}\n"
        )
        if a.accessibility_note:
            body += f"Accessibility note: {a.accessibility_note}\n"
        action = gate.queue_draft(
            claim_no=c.claim_no,
            kind="family_outreach_draft",
            channel=channel,
            recipient=c.policyholder,
            subject=f"Update on your wildfire claim {c.claim_no}",
            body=body,
            evidence_ids=ev_ids,
        )
        queued.append(action.to_dict())
    return queued
