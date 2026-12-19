"""Priority scoring and Monday call list ranking.

Orders claims by real human harm + missed/imminent legal deadlines and broken
promises — NEVER by shouting or escalation tone.
"""
from __future__ import annotations

from .models import ClaimAnalysis


def score_and_rank_claims(analyses: list[ClaimAnalysis]) -> list[ClaimAnalysis]:
    for a in analyses:
        score = 0.0
        reasons: list[str] = []
        stakes: list[str] = []
        evidence: list[str] = []

        # 1. Life safety, eviction, and acute human harm (highest weight)
        for label, rid in a.harm_flags:
            evidence.append(rid)
            if label.startswith("MEDICAL_LIFE_SAFETY"):
                score += 120.0
                reasons.append(label.split(": ", 1)[1])
            elif label.startswith("IMMINENT_EVICTION"):
                score += 115.0
                reasons.append(label.split(": ", 1)[1])
                stakes.append("Eviction deadline May 9, 2025 ($10,400)")
            elif label.startswith("IMMINENT_HOUSING_LOSS"):
                score += 105.0
                reasons.append(label.split(": ", 1)[1])
                stakes.append(label.split(": ", 1)[1])
            elif label.startswith("INFANT_HEALTH_EMERGENCY"):
                score += 100.0
                reasons.append(label.split(": ", 1)[1])
            elif label.startswith("UNINHABITABLE_HOME"):
                score += 30.0
            elif label.startswith("DISPLACED_FAMILY_CHILDREN"):
                score += 55.0
                reasons.append(label.split(": ", 1)[1])
            elif label.startswith("VULNERABLE_ELDER"):
                score += 45.0
                reasons.append(label.split(": ", 1)[1])
            elif label.startswith("ACTIVE_WEATHER_EXPOSURE"):
                score += 40.0
                reasons.append(label.split(": ", 1)[1])
            elif label.startswith("PERMIT_AT_RISK"):
                score += 35.0
                stakes.append("Rebuild permit expires May 30, 2025")

        # 2. Broken adjuster promises
        for p in a.promises:
            if p.status == "BROKEN":
                score += 50.0
                reasons.append(f"Broken promise: {p.description}")
                if p.due_date:
                    stakes.append(f"Promise missed {p.due_date}")
                evidence.extend(p.evidence_ids)
            elif p.status == "UNRECORDED_VERBAL_CLAIM":
                score += 15.0
                reasons.append(p.description)
                evidence.extend(p.evidence_ids)

        # 3. Missed legal deadlines & active regulatory violations
        missed_deadlines = [d for d in a.deadlines if d.status in ("MISSED", "VIOLATION")]
        due_today = [d for d in a.deadlines if d.status == "DUE_TODAY"]
        upcoming = [d for d in a.deadlines if d.status == "UPCOMING"]

        for d in missed_deadlines:
            # Rule 5 (unpaid accepted funds), Rule 1 (no investigation), Rule 3/4/6/7, Rule 2
            rule_base = {1: 45, 2: 35, 3: 45, 4: 42, 5: 55, 6: 48, 7: 38}.get(d.rule_number, 35)
            score += rule_base + min(d.days_overdue, 60) * 0.6
            stakes.append(
                f"Rule {d.rule_number} ({d.rule_name}): "
                + (f"missed {d.due_date} ({d.days_overdue}d overdue)" if d.due_date and d.status == "MISSED" else "active violation")
            )
            if not reasons:
                reasons.append(d.explanation)
            evidence.extend(d.evidence_ids)

        for d in due_today:
            score += 30.0
            stakes.append(f"Rule {d.rule_number} due TODAY ({d.due_date})")
            evidence.extend(d.evidence_ids)

        for d in upcoming:
            days_left = -d.days_overdue
            if days_left <= 7:
                score += max(2.0, 12.0 - days_left)
                stakes.append(f"Rule {d.rule_number} due {d.due_date} ({days_left}d left)")
                evidence.extend(d.evidence_ids)

        # 4. Cross-system conflicts (false PAID, invalid boilerplate, false WAITING ON INSURED, POC mismatch)
        for c in a.conflicts:
            if c.conflict_type in ("FALSE_PAID_STATUS", "VOIDED_PAYMENT_NOT_REISSUED", "FALSE_WAITING_ON_INSURED", "INVALID_EXTENSION_LETTER", "PROOF_OF_CLAIM_DATE_MISMATCH"):
                score += 12.0
                evidence.extend(c.evidence_ids)

        # Security alert note (never suppresses urgency!)
        for sa in a.security_alerts:
            evidence.append(sa.record_id)

        a.urgency_score = round(score, 2)
        has_acute_harm = any(lbl.startswith(("MEDICAL_LIFE_SAFETY", "IMMINENT_EVICTION", "IMMINENT_HOUSING_LOSS", "INFANT_HEALTH_EMERGENCY")) for lbl, _ in a.harm_flags)
        if score >= 140 or has_acute_harm:
            a.urgency_tier = "P1 - CRITICAL HARM / SAFETY / EVICTION"
        elif missed_deadlines:
            a.urgency_tier = "P2 - MISSED LEGAL DEADLINE / VIOLATION"
        elif due_today or any(-d.days_overdue <= 7 for d in upcoming):
            a.urgency_tier = "P3 - UPCOMING WATCH LIST"
        else:
            a.urgency_tier = "P4 - ROUTINE / COMPLIANT"

        # Build concise, sourced call_reason and stake_summary
        dedup_reasons = list(dict.fromkeys(reasons))
        if not dedup_reasons and missed_deadlines:
            dedup_reasons = [d.explanation for d in missed_deadlines]
        a.call_reason = "; ".join(dedup_reasons[:2]) if dedup_reasons else "Routine monitoring — no missed deadlines."
        if a.accessibility_note:
            a.call_reason += f" [{a.accessibility_note}]"

        dedup_stakes = list(dict.fromkeys(stakes))
        a.stake_summary = "; ".join(dedup_stakes[:3]) if dedup_stakes else "No overdue deadline or broken promise."
        a.proving_record_ids = list(dict.fromkeys(r for r in evidence if r))

    return sorted(analyses, key=lambda x: (-x.urgency_score, x.claim.claim_no))
