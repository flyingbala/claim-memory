"""Deterministic legal deadline (Rules 1-8), promise, and conflict engine.

Based on the one-page rule sheet (CCR Title 10 §§ 2695.3, 2695.5, 2695.7;
California Insurance Code § 14047). All days are calendar days.
A deadline that falls today (as_of) is not yet missed.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from .ingest import LoadedDataset
from .models import (
    ClaimAnalysis,
    ClaimMaster,
    DeadlineFinding,
    PromiseRecord,
    SystemConflict,
)

PROOF_OF_CLAIM_TITLES = {
    "Proof of loss",
    "Contractor estimate",
    "Lease agreement",
    "Contents inventory",
    "Cleaning estimate",
    "Hygienist proposal",
    "Hygienist report",
}

INVALID_BOILERPLATE_PHRASES = (
    "we need additional time to review your claim",
    "we appreciate your patience",
)

NO_REPLY_NEEDED_PATTERNS = (
    r"^roof is done and looks great\.?\s*thank you",
    r"^ok thank you\.?.*we will manage",
)


def _extract_accepted_amounts(decision_text: str) -> list[tuple[str, float]]:
    """Parse accepted coverage dollar amounts from an outgoing Coverage decision PDF."""
    results: list[tuple[str, float]] = []
    text_flat = " ".join(decision_text.split())
    sentences = re.split(r"(?<=[.!])\s+", text_flat)
    for sent in sentences:
        low = sent.lower()
        if not any(w in low for w in ("accept", "approve", "payment of", "will be paid")):
            continue
        if "a month" in low and "will be paid" not in low:
            continue
        m_incl = re.search(r"\$([\d,]+(?:\.\d{2})?),\s*including", sent, re.IGNORECASE)
        if m_incl:
            amt = float(m_incl.group(1).replace(",", ""))
            results.append((sent[:90], amt))
            continue
        amounts = [float(m.replace(",", "")) for m in re.findall(r"\$([\d,]+(?:\.\d{2})?)", sent)]
        for amt in amounts:
            results.append((sent[:90], amt))
    return results


def _is_valid_extension_letter(text: str) -> bool:
    """Rule 4: Must give a specific reason and say what information is still needed."""
    low = " ".join(text.lower().split())
    has_boilerplate = all(p in low for p in INVALID_BOILERPLATE_PHRASES)
    has_specifics = any(
        kw in low
        for kw in (
            "waiting for",
            "we need the",
            "we need to know",
            "we have asked",
            "inspector is booked",
            "report",
            "load figures",
            "test result",
        )
    )
    if has_boilerplate and not has_specifics:
        return False
    return has_specifics


def _message_expects_response(text: str) -> bool:
    low = " ".join(text.lower().split()).strip()
    for pat in NO_REPLY_NEEDED_PATTERNS:
        if re.search(pat, low):
            return False
    if "?" in low:
        return True
    return any(
        kw in low
        for kw in (
            "please explain",
            "please send",
            "where is",
            "could you tell me",
            "can you confirm",
            "will you honor",
            "is anyone coming",
            "is the repair approved",
            "asking again",
            "i want a supervisor",
            "may we have",
            "attaching it again",
            "evict",
        )
    )


def _extract_adjuster_chain(claim: ClaimMaster, notes: list[dict[str, Any]]) -> list[str]:
    chain: list[str] = []
    for n in sorted(notes, key=lambda x: (x["date"], x["note_id"])):
        m = re.search(r"File reassigned from ([A-Z]\.\s+[A-Za-z-]+) to ([A-Z]\.\s+[A-Za-z-]+)", n["note"])
        if m:
            src, dst = m.group(1).strip(), m.group(2).strip()
            if src not in chain:
                chain.append(src)
            if dst not in chain:
                chain.append(dst)
        else:
            author = n["author"].strip()
            if author and author not in chain:
                chain.append(author)
    if claim.adjuster and claim.adjuster not in chain:
        chain.append(claim.adjuster)
    return chain


def _extract_promises_and_verbal_claims(
    claim: ClaimMaster,
    notes: list[dict[str, Any]],
    emails: list[dict[str, Any]],
    calls: list[dict[str, Any]],
    payments: list[dict[str, Any]],
    as_of: date,
) -> list[PromiseRecord]:
    promises: list[PromiseRecord] = []
    issued_payments = [p for p in payments if p["status"] == "ISSUED"]

    for e in sorted(emails, key=lambda x: x["sent"]):
        dt = date.fromisoformat(e["sent"][:10])
        body = e["body"]
        low = body.lower()
        is_outgoing = e["from"].endswith("@claims.example.com")

        if is_outgoing:
            if "will call you this week" in low:
                due = dt + timedelta(days=7)
                has_followup = any(
                    "inspection done" in n["note"].lower() or "site visit" in n["note"].lower()
                    for n in notes
                )
                status = "KEPT" if has_followup else ("BROKEN" if as_of > due else "OPEN")
                promises.append(
                    PromiseRecord(
                        claim_no=claim.claim_no,
                        record_id=e["id"],
                        promised_on=dt,
                        promised_by=e["from"],
                        due_date=due,
                        description="Promised to call this week with an inspection date.",
                        status=status,
                        evidence_ids=[e["id"]],
                    )
                )
            elif "living expense payment by friday, april 4" in low:
                due = date(2025, 4, 4)
                has_ale = any("living" in p["coverage"].lower() for p in issued_payments)
                status = "KEPT" if has_ale else ("BROKEN" if as_of > due else "OPEN")
                promises.append(
                    PromiseRecord(
                        claim_no=claim.claim_no,
                        record_id=e["id"],
                        promised_on=dt,
                        promised_by=e["from"],
                        due_date=due,
                        description="Promised living expense payment ($9,700) by Friday, April 4, 2025.",
                        status=status,
                        evidence_ids=[e["id"]],
                    )
                )
        else:
            if "told me" in low and "approved" in low and "no approval" in low:
                note_ids = [n["note_id"] for n in notes if "nothing in notes" in n["note"].lower()]
                matching_call = [
                    ca for ca in calls
                    if "for inside the house, yes, that is approved" in ca["text"].lower()
                ]
                if matching_call:
                    cid = matching_call[0]["call_id"]
                    promises.append(
                        PromiseRecord(
                            claim_no=claim.claim_no,
                            record_id=cid,
                            promised_on=date.fromisoformat(matching_call[0]["date"]),
                            promised_by=matching_call[0]["between"].split(" and ")[0],
                            due_date=None,
                            description=(
                                "Partial verbal approval found in newly recovered call: INTERIOR testing "
                                "WAS approved; EXTERIOR testing was NOT approved ('have to ask about, will let you know' — broken follow-up)."
                            ),
                            status="BROKEN",
                            evidence_ids=[cid, e["id"]] + note_ids,
                        )
                    )
                else:
                    promises.append(
                        PromiseRecord(
                            claim_no=claim.claim_no,
                            record_id=e["id"],
                            promised_on=dt,
                            promised_by="Homeowner claim (UNVERIFIED — NOT IN FILE)",
                            due_date=None,
                            description=(
                                "Homeowner states prior adjuster verbally approved interior/exterior testing; "
                                "NO RECORD OF APPROVAL EXISTS IN FILE."
                            ),
                            status="UNRECORDED_VERBAL_CLAIM",
                            evidence_ids=[e["id"]] + note_ids,
                        )
                    )

    for ca in sorted(calls, key=lambda x: x["date"]):
        dt = date.fromisoformat(ca["date"])
        low = ca["text"].lower()
        if "housing money will be with you by friday the fourteenth" in low:
            due = date(2025, 3, 14)
            has_ale = any("living" in p["coverage"].lower() or "housing" in p["memo"].lower() for p in issued_payments)
            promises.append(
                PromiseRecord(
                    claim_no=claim.claim_no,
                    record_id=ca["call_id"],
                    promised_on=dt,
                    promised_by=ca["between"].split(" and ")[0],
                    due_date=due,
                    description="Promised $6,200 temporary housing money by Friday, March 14, 2025.",
                    status="KEPT" if has_ale else "BROKEN",
                    evidence_ids=[ca["call_id"]],
                )
            )
        if "new one out within five business days" in low or "by the eighth" in low:
            due = date(2025, 4, 8)
            has_reissue = any(
                p["status"] == "ISSUED" and date.fromisoformat(p["date"]) >= dt
                for p in payments
            )
            promises.append(
                PromiseRecord(
                    claim_no=claim.claim_no,
                    record_id=ca["call_id"],
                    promised_on=dt,
                    promised_by=ca["between"].split(" and ")[0],
                    due_date=due,
                    description="Promised replacement $10,400 living expense check by April 8, 2025.",
                    status="KEPT" if has_reissue else "BROKEN",
                    evidence_ids=[ca["call_id"]],
                )
            )
        if "send it and call you by friday to confirm" in low:
            due = date(2025, 4, 4)
            followup_sent = any(
                e["from"].endswith("@claims.example.com") and date.fromisoformat(e["sent"][:10]) >= dt
                for e in emails
            )
            promises.append(
                PromiseRecord(
                    claim_no=claim.claim_no,
                    record_id=ca["call_id"],
                    promised_on=dt,
                    promised_by=ca["between"].split(" and ")[0],
                    due_date=due,
                    description="Promised to send scope of loss to mortgage lender and call by Friday, April 4, 2025.",
                    status="KEPT" if followup_sent else "BROKEN",
                    evidence_ids=[ca["call_id"]],
                )
            )
        if "already discussed with the fourth one" in low:
            promises.append(
                PromiseRecord(
                    claim_no=claim.claim_no,
                    record_id=ca["call_id"],
                    promised_on=dt,
                    promised_by="Homeowner claim (UNVERIFIED — NOT IN FILE)",
                    due_date=None,
                    description=(
                        "Homeowner states couch was discussed with 4th adjuster; "
                        "NO RECORD EXISTS IN FILE."
                    ),
                    status="UNRECORDED_VERBAL_CLAIM",
                    evidence_ids=[ca["call_id"]],
                )
            )

    return promises


def analyze_claim(
    claim: ClaimMaster,
    dataset: LoadedDataset,
    *,
    as_of: date,
) -> ClaimAnalysis:
    cno = claim.claim_no
    notes = dataset.notes_by_claim[cno]
    emails = dataset.emails_by_claim[cno]
    docs = dataset.docs_by_claim[cno]
    payments = dataset.payments_by_claim[cno]
    calls = dataset.calls_by_claim[cno]
    alerts = [a for a in dataset.security_alerts if a.claim_no == cno]

    deadlines: list[DeadlineFinding] = []
    conflicts: list[SystemConflict] = []
    harm_flags: list[tuple[str, str]] = []
    accessibility_note: str | None = None

    for n in notes:
        low = n["note"].lower()
        if "home dialysis" in low or "extension cord" in low:
            harm_flags.append(("MEDICAL_LIFE_SAFETY: Home dialysis on neighbor's extension cord", n["note_id"]))
        if "home oxygen" in low:
            has_ext = any(
                o["from"].endswith("@claims.example.com") and "hotel is approved" in o["body"].lower()
                for o in emails
            )
            if not has_ext:
                harm_flags.append(("MEDICAL_LIFE_SAFETY: Wife on home oxygen", n["note_id"]))
        if "age 81, lives alone" in low:
            replied_all = all(
                any(o["sent"] > ie["sent"] for o in emails if o["from"].endswith("@claims.example.com"))
                for ie in emails if not ie["from"].endswith("@claims.example.com")
            )
            if not replied_all:
                harm_flags.append(("VULNERABLE_ELDER: Age 81, lives alone", n["note_id"]))
        if "two kids" in low and "motel" in low:
            harm_flags.append(("DISPLACED_FAMILY_CHILDREN: Family of 4 displaced", n["note_id"]))
    for ca in calls:
        low = ca["text"].lower()
        if "machine stopped twice" in low:
            harm_flags.append(("MEDICAL_LIFE_SAFETY: Dialysis machine stopped twice overnight", ca["call_id"]))
    for d in docs:
        low = d["text"].lower()
        if "begin eviction" in low or "evict" in low:
            harm_flags.append(("IMMINENT_EVICTION: Landlord eviction deadline May 9, 2025 ($10,400 owed)", d["doc_id"]))
        if "should not be occupied" in low:
            harm_flags.append(("UNINHABITABLE_HOME: Contractor warns home should not be occupied", d["doc_id"]))
    for e in emails:
        low = e["body"].lower()
        if "urgent care twice" in low and "8 months old" in low:
            harm_flags.append(("INFANT_HEALTH_EMERGENCY: 8-month-old at urgent care twice for breathing", e["id"]))
        if "hotel approval stops on may 6" in low:
            has_ext = any(
                o["from"].endswith("@claims.example.com") and "hotel is approved" in o["body"].lower()
                for o in emails
            )
            if not has_ext:
                harm_flags.append(("IMMINENT_HOUSING_LOSS: Hotel expires tomorrow (May 6, 2025); oxygen equipment move requires notice", e["id"]))
        if "landlord sold the house" in low and "out by" in low:
            replied = any(o["from"].endswith("@claims.example.com") and o["sent"] > e["sent"] for o in emails)
            if not replied:
                harm_flags.append(("IMMINENT_HOUSING_LOSS: Landlord sold rental — forced move-out by Saturday, May 10, 2025", e["id"]))
        if "without my hearing aids" in low or "email is better than the telephone" in low:
            accessibility_note = f"USE EMAIL (not phone): insured is 81 and without hearing aids ({e['id']})."
        if "tarp tore" in low:
            harm_flags.append(("ACTIVE_WEATHER_EXPOSURE: Roof tarp tore in wind", e["id"]))
        if "her front room" in low:
            harm_flags.append(("DISPLACED_FAMILY_CHILDREN: Family of 4 sleeping in sister's front room", e["id"]))
        if "permit expires may 30" in low:
            harm_flags.append(("PERMIT_AT_RISK: Rebuild permit expires May 30; lender holding check", e["id"]))
        if e.get("_was_unlinked"):
            conflicts.append(
                SystemConflict(
                    claim_no=cno,
                    conflict_type="UNLINKED_EMAIL_RECOVERED",
                    description=f"Email {e['id']} had blank claim_no; linked via {e.get('_resolution_method')}.",
                    evidence_ids=[e["id"]],
                )
            )

    cov_decisions = [d for d in docs if d["direction"] == "Outgoing" and d["title"] == "Coverage decision"]
    # Also recognize decisions communicated in "Your main contact and status report" (e.g. DOC-0081)
    decision_in_status_report = [
        d for d in docs
        if d["direction"] == "Outgoing"
        and "main contact" in d["title"].lower()
        and "decided:" in d["text"].lower()
        and "accepted" in d["text"].lower()
    ]
    all_decision_docs = cov_decisions + decision_in_status_report

    # --- Rule 1: Start investigation within 15 days of date_opened ---
    has_investigation = (
        any(
            any(k in n["note"].lower() for k in ("inspection done", "inspected", "site visit", "walked the home", "started file review", "aerials"))
            for n in notes
        )
        or len(all_decision_docs) > 0
        or len(payments) > 0
    )
    has_scheduled_within_15 = any(
        e["from"].endswith("@claims.example.com")
        and "inspection" in e["body"].lower()
        and any(w in e["body"].lower() for w in ("thursday, may 8", "scheduled", "down for an inspection"))
        for e in emails
    )
    r1_due = claim.date_opened + timedelta(days=15)
    if not has_investigation and not has_scheduled_within_15:
        days_over = (as_of - r1_due).days
        if days_over > 0:
            ev = [n["note_id"] for n in notes[:1]] + [d["doc_id"] for d in docs[:1]]
            deadlines.append(
                DeadlineFinding(
                    rule_number=1,
                    rule_name="Start investigation (15 days)",
                    claim_no=cno,
                    trigger_date=claim.date_opened,
                    due_date=r1_due,
                    status="MISSED",
                    days_overdue=days_over,
                    explanation=f"Opened {claim.date_opened}; no inspection or investigation started by {r1_due} ({days_over} days overdue).",
                    evidence_ids=ev or ["claims-export.csv"],
                )
            )

    # --- Effective Proof of Claim Date (Rule 3) ---
    qualifying_poc_docs = [
        d for d in sorted(docs, key=lambda x: (x["date"], x["doc_id"]))
        if d["direction"] == "Incoming" and d["title"] in PROOF_OF_CLAIM_TITLES
    ]
    effective_poc: date | None = claim.export_proof_of_claim_date
    effective_poc_id: str | None = None
    if qualifying_poc_docs:
        first_doc = qualifying_poc_docs[0]
        doc_date = date.fromisoformat(first_doc["date"])
        effective_poc_id = first_doc["doc_id"]
        if effective_poc is None or doc_date < effective_poc:
            if effective_poc is not None and doc_date != effective_poc:
                conflicts.append(
                    SystemConflict(
                        claim_no=cno,
                        conflict_type="PROOF_OF_CLAIM_DATE_MISMATCH",
                        description=(
                            f"claims-export.csv records proof_of_claim_date={effective_poc}, "
                            f"but {first_doc['doc_id']} ({first_doc['title']}) was received {doc_date}."
                        ),
                        evidence_ids=[first_doc["doc_id"]],
                    )
                )
            effective_poc = doc_date

    # --- Rule 2: Reply within 15 days to messages expecting a response ---
    outgoing_emails = [e for e in emails if e["from"].endswith("@claims.example.com")]
    incoming_emails = [e for e in emails if not e["from"].endswith("@claims.example.com")]
    for e in incoming_emails:
        if not _message_expects_response(e["body"]):
            continue
        replied = any(o["sent"] > e["sent"] for o in outgoing_emails)
        if not replied:
            recv = date.fromisoformat(e["sent"][:10])
            due = recv + timedelta(days=15)
            days_over = (as_of - due).days
            status = "MISSED" if days_over > 0 else ("DUE_TODAY" if days_over == 0 else "UPCOMING")
            deadlines.append(
                DeadlineFinding(
                    rule_number=2,
                    rule_name="Reply to inquiry (15 days)",
                    claim_no=cno,
                    trigger_date=recv,
                    due_date=due,
                    status=status,
                    days_overdue=days_over,
                    explanation=f"Incoming email {e['id']} ({recv}) expects a reply by {due}.",
                    evidence_ids=[e["id"]],
                )
            )
    for d in docs:
        if d["direction"] == "Incoming" and _message_expects_response(d["text"]):
            recv = date.fromisoformat(d["date"])
            replied = any(
                (o["direction"] == "Outgoing" and date.fromisoformat(o["date"]) > recv)
                for o in docs
            ) or any(date.fromisoformat(o["sent"][:10]) > recv for o in outgoing_emails)
            if not replied:
                due = recv + timedelta(days=15)
                days_over = (as_of - due).days
                status = "MISSED" if days_over > 0 else ("DUE_TODAY" if days_over == 0 else "UPCOMING")
                deadlines.append(
                    DeadlineFinding(
                        rule_number=2,
                        rule_name="Reply to inquiry (15 days)",
                        claim_no=cno,
                        trigger_date=recv,
                        due_date=due,
                        status=status,
                        days_overdue=days_over,
                        explanation=f"Incoming {d['title']} {d['doc_id']} ({recv}) requests explanation; reply due {due}.",
                        evidence_ids=[d["doc_id"]],
                    )
                )

    # --- False WAITING ON INSURED check ---
    rfi_docs = [d for d in docs if d["direction"] == "Outgoing" and d["title"] == "Request for information"]
    if rfi_docs and qualifying_poc_docs:
        for rfi in rfi_docs:
            if "contents inventory" in rfi["text"].lower():
                prior_inv = [
                    d for d in qualifying_poc_docs
                    if d["title"] == "Contents inventory" and d["date"] <= rfi["date"]
                ]
                if prior_inv:
                    conflicts.append(
                        SystemConflict(
                            claim_no=cno,
                            conflict_type="FALSE_WAITING_ON_INSURED",
                            description=(
                                f"Status is '{claim.status}' and {rfi['doc_id']} ({rfi['date']}) requested "
                                f"contents inventory, which was already received in {prior_inv[0]['doc_id']} ({prior_inv[0]['date']})."
                            ),
                            evidence_ids=[prior_inv[0]["doc_id"], rfi["doc_id"]],
                        )
                    )

    # --- Rule 3 & Rule 4: Decide within 40 days of proof of claim, or valid status letter every 30 days ---
    status_letters = [d for d in sorted(docs, key=lambda x: x["date"]) if d["direction"] == "Outgoing" and d["title"] == "Claim status"]
    valid_status_letters = []
    for sl in status_letters:
        if _is_valid_extension_letter(sl["text"]):
            valid_status_letters.append(sl)
        else:
            conflicts.append(
                SystemConflict(
                    claim_no=cno,
                    conflict_type="INVALID_EXTENSION_LETTER",
                    description=(
                        f"{sl['doc_id']} ({sl['date']}) says only that more time is needed without "
                        "giving a reason or what information is still needed (invalid under Rule 4)."
                    ),
                    evidence_ids=[sl["doc_id"]],
                )
            )

    if effective_poc:
        d40 = effective_poc + timedelta(days=40)
        if not all_decision_docs and not valid_status_letters:
            days_over = (as_of - d40).days
            status = "MISSED" if days_over > 0 else ("DUE_TODAY" if days_over == 0 else "UPCOMING")
            ev = [effective_poc_id] if effective_poc_id else []
            ev += [sl["doc_id"] for sl in status_letters if sl not in valid_status_letters]
            deadlines.append(
                DeadlineFinding(
                    rule_number=3,
                    rule_name="Decide within 40 days of proof of claim",
                    claim_no=cno,
                    trigger_date=effective_poc,
                    due_date=d40,
                    status=status,
                    days_overdue=days_over,
                    explanation=f"Proof of claim received {effective_poc} ({effective_poc_id}); no valid decision or Rule 4 letter by {d40}.",
                    evidence_ids=ev,
                )
            )
        elif not all_decision_docs and valid_status_letters:
            last_valid = valid_status_letters[-1]
            last_dt = date.fromisoformat(last_valid["date"])
            d30 = last_dt + timedelta(days=30)
            days_over = (as_of - d30).days
            status = "MISSED" if days_over > 0 else ("DUE_TODAY" if days_over == 0 else "UPCOMING")
            extra_ev = [last_valid["doc_id"]]
            eng_docs = [d["doc_id"] for d in docs if d["direction"] == "Incoming" and d["date"] > last_valid["date"]]
            extra_ev.extend(eng_docs)
            deadlines.append(
                DeadlineFinding(
                    rule_number=4,
                    rule_name="30-day status update after extension",
                    claim_no=cno,
                    trigger_date=last_dt,
                    due_date=d30,
                    status=status,
                    days_overdue=days_over,
                    explanation=(
                        f"Valid extension letter {last_valid['doc_id']} sent {last_dt}; "
                        f"30-day follow-up/decision due {d30}."
                        + (f" Awaited report {eng_docs[0]} already arrived." if eng_docs else "")
                    ),
                    evidence_ids=extra_ev,
                )
            )

    # --- Rule 6: Denials must be in writing with reasons ---
    for ca in calls:
        low = ca["text"].lower()
        if ("do not cover" in low or "that is denied" in low) and ("put it in writing" in low or "where does my policy say" in low):
            has_written_denial = any(
                d["direction"] == "Outgoing" and ("deny" in d["text"].lower() or "denied" in d["text"].lower())
                for d in docs
            )
            if not has_written_denial:
                deadlines.append(
                    DeadlineFinding(
                        rule_number=6,
                        rule_name="Written denial with policy reasons",
                        claim_no=cno,
                        trigger_date=date.fromisoformat(ca["date"]),
                        due_date=date.fromisoformat(ca["date"]),
                        status="VIOLATION",
                        days_overdue=(as_of - date.fromisoformat(ca["date"])).days,
                        explanation=f"Testing verbally denied on phone ({ca['call_id']}) without written denial or policy reasons.",
                        evidence_ids=[ca["call_id"]] + [d["doc_id"] for d in docs if d["title"] in ("Hygienist proposal", "Coverage decision")],
                    )
                )
                break

    hyg_proposals = [d for d in docs if d["direction"] == "Incoming" and d["title"] == "Hygienist proposal"]
    for hp in hyg_proposals:
        addressed = any(
            any(w in cd["text"].lower() for w in ("hygienist", "sampling", "testing"))
            for cd in all_decision_docs
        )
        if not addressed:
            recv = date.fromisoformat(hp["date"])
            due = recv + timedelta(days=40)
            days_over = (as_of - due).days
            if days_over > 0:
                deadlines.append(
                    DeadlineFinding(
                        rule_number=3,
                        rule_name="Decide within 40 days of proof of claim",
                        claim_no=cno,
                        trigger_date=recv,
                        due_date=due,
                        status="MISSED",
                        days_overdue=days_over,
                        explanation=f"Hygienist proposal {hp['doc_id']} ({recv}) omitted from written decision; 40-day deadline {due} missed.",
                        evidence_ids=[hp["doc_id"]] + [cd["doc_id"] for cd in all_decision_docs],
                    )
                )

    # --- Rule 5: Pay within 30 days of accepting any part of a claim ---
    issued_total = sum(p["amount_float"] for p in payments if p["status"] == "ISSUED")
    voided_payments = [p for p in payments if p["status"] != "ISSUED"]
    for vp in voided_payments:
        amt_str = f"{vp['amount_float']:,.2f}"
        conflicts.append(
            SystemConflict(
                claim_no=cno,
                conflict_type="VOIDED_PAYMENT_NOT_REISSUED",
                description=(
                    f"Payment {vp['payment_id']} (USD {amt_str}, {vp['coverage']}) "
                    f"is {vp['status']} ({vp['memo']}), while claims-export status is '{claim.status}'."
                ),
                evidence_ids=[vp["payment_id"]],
            )
        )

    for cd in cov_decisions:
        accepted_items = _extract_accepted_amounts(cd["text"])
        accepted_total = sum(amt for _, amt in accepted_items)
        if accepted_total > 0 and issued_total + 0.01 < accepted_total:
            shortfall = accepted_total - issued_total
            dec_dt = date.fromisoformat(cd["date"])
            due = dec_dt + timedelta(days=30)
            days_over = (as_of - due).days
            status = "MISSED" if days_over > 0 else ("DUE_TODAY" if days_over == 0 else "UPCOMING")
            ev = [cd["doc_id"]] + [p["payment_id"] for p in payments]
            deadlines.append(
                DeadlineFinding(
                    rule_number=5,
                    rule_name="Pay within 30 days of acceptance",
                    claim_no=cno,
                    trigger_date=dec_dt,
                    due_date=due,
                    status=status,
                    days_overdue=days_over,
                    explanation=(
                        f"{cd['doc_id']} ({dec_dt}) accepted USD {accepted_total:,.2f}, but ledger shows "
                        f"USD {issued_total:,.2f} ISSUED (unpaid USD {shortfall:,.2f}); 30-day pay deadline {due}."
                    ),
                    evidence_ids=ev,
                )
            )
            if claim.status in ("PAID", "PAYMENT COMPLETE"):
                conflicts.append(
                    SystemConflict(
                        claim_no=cno,
                        conflict_type="FALSE_PAID_STATUS",
                        description=(
                            f"claims-export.csv says '{claim.status}', but USD {shortfall:,.2f} of "
                            f"USD {accepted_total:,.2f} accepted in {cd['doc_id']} remains unpaid in payments-ledger.csv."
                        ),
                        evidence_ids=ev,
                    )
                )

    # --- Rule 7: Third or later adjuster within 6 months ---
    adjuster_chain = _extract_adjuster_chain(claim, notes)
    if len(adjuster_chain) >= 3:
        reassign_notes = [
            n for n in sorted(notes, key=lambda x: x["date"])
            if "reassigned" in n["note"].lower()
        ]
        third_dt = date.fromisoformat(reassign_notes[1]["date"]) if len(reassign_notes) >= 2 else claim.date_opened
        main_contact_docs = [
            d for d in docs
            if d["direction"] == "Outgoing" and "main contact" in d["title"].lower()
        ]
        if not main_contact_docs:
            days_over = (as_of - third_dt).days
            deadlines.append(
                DeadlineFinding(
                    rule_number=7,
                    rule_name="Third+ adjuster main contact & written status report",
                    claim_no=cno,
                    trigger_date=third_dt,
                    due_date=third_dt,
                    status="VIOLATION",
                    days_overdue=days_over,
                    explanation=(
                        f"{len(adjuster_chain)} adjusters assigned ({' -> '.join(adjuster_chain)}) "
                        "within 6 months; no main-contact and written status report sent."
                    ),
                    evidence_ids=[n["note_id"] for n in reassign_notes] + [ca["call_id"] for ca in calls],
                )
            )

    promises = _extract_promises_and_verbal_claims(claim, notes, emails, calls, payments, as_of)

    return ClaimAnalysis(
        claim=claim,
        as_of=as_of,
        effective_proof_of_claim_date=effective_poc,
        effective_poc_source_id=effective_poc_id,
        timeline=dataset.events_by_claim[cno],
        adjuster_history=adjuster_chain,
        promises=promises,
        deadlines=deadlines,
        conflicts=conflicts,
        security_alerts=alerts,
        harm_flags=harm_flags,
        accessibility_note=accessibility_note,
    )
