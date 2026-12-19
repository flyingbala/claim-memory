"""Ingest claim files from 6 heterogeneous sources with schema-drift resilience
and incremental delta overlay support (e.g., Monday base + Wednesday delta).
"""
from __future__ import annotations

import csv
import glob
import json
import re
import subprocess
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .models import ClaimMaster, SecurityAlert, TimelineEvent
from .sanitize import sanitize_untrusted_text

COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "claim_no": ("claim_no", "claim_number", "claim_id"),
    "policyholder": ("policyholder", "insured", "insured_name"),
    "address": ("address", "property_address"),
    "loss_type": ("loss_type", "peril_type"),
    "date_opened": ("date_opened", "opened_date", "fnol_date"),
    "proof_of_claim_date": ("proof_of_claim_date", "pol_received", "poc_date", "proof_received"),
    "status": ("status", "claim_status"),
    "adjuster": ("adjuster", "assigned_to", "handler"),
    "dwelling_limit": ("dwelling_limit",),
    "contents_limit": ("contents_limit",),
    "living_expense_limit": ("living_expense_limit",),
}


@dataclass
class LoadedDataset:
    claims: dict[str, ClaimMaster]
    events_by_claim: dict[str, list[TimelineEvent]]
    payments_by_claim: dict[str, list[dict[str, Any]]]
    docs_by_claim: dict[str, list[dict[str, Any]]]
    emails_by_claim: dict[str, list[dict[str, Any]]]
    notes_by_claim: dict[str, list[dict[str, Any]]]
    calls_by_claim: dict[str, list[dict[str, Any]]]
    security_alerts: list[SecurityAlert] = field(default_factory=list)
    unlinked_resolutions: list[dict[str, Any]] = field(default_factory=list)
    schema_warnings: list[str] = field(default_factory=list)


def _extract_pdf_text(pdf_path: Path) -> str:
    res = subprocess.run(
        ["pdftotext", "-layout", str(pdf_path), "-"],
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def parse_flexible_date(val: str) -> date | None:
    """Parse ISO (YYYY-MM-DD), US (MM/DD/YYYY), or long English dates."""
    s = (val or "").strip()
    if not s:
        return None
    # ISO timestamp or date
    if re.match(r"^\d{4}-\d{2}-\d{2}", s):
        return date.fromisoformat(s[:10])
    for fmt in ("%m/%d/%Y", "%m-%d-%Y", "%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Unrecognized date format: {s!r}")


def _resolve_col(row: dict[str, str], canonical: str, warnings: list[str], source_name: str) -> str:
    for alias in COLUMN_ALIASES[canonical]:
        if alias in row:
            if alias != canonical:
                msg = f"{source_name}: column '{canonical}' mapped from renamed header '{alias}'"
                if msg not in warnings:
                    warnings.append(msg)
            return row[alias]
    raise KeyError(f"{source_name}: missing required column '{canonical}' (aliases: {COLUMN_ALIASES[canonical]})")


def _resolve_unlinked_email(
    email: dict[str, Any],
    claims: dict[str, ClaimMaster],
) -> tuple[str | None, str]:
    sender = (email.get("from") or "").lower()
    haystack = f"{email.get('subject', '')} {email.get('body', '')}".lower()

    addr_hits: list[str] = []
    for cno, c in claims.items():
        street = c.address.split(",")[0].strip().lower()
        parts = street.split()
        short_street = " ".join(parts[:3]) if len(parts) >= 3 else street
        if street in haystack or (len(parts) >= 2 and f"{parts[0]} {parts[1]}" in haystack) or short_street in haystack:
            addr_hits.append(cno)
    if len(addr_hits) == 1:
        return addr_hits[0], "matched_by_street_address"

    name_hits: list[str] = []
    local_part = sender.split("@")[0].replace(".", " ").replace("_", " ")
    for cno, c in claims.items():
        full = c.policyholder.lower()
        parts = full.split()
        first, last = parts[0], parts[-1]
        if full in haystack or (first in local_part and last in local_part):
            name_hits.append(cno)
    if len(name_hits) == 1:
        return name_hits[0], "matched_by_full_name_or_email"

    to_addr = (email.get("to") or "").lower()
    adj_hits: list[str] = []
    for cno, c in claims.items():
        last = c.policyholder.split()[-1].lower()
        adj_last = c.adjuster.split()[-1].lower()
        if (last in sender or last in haystack) and adj_last in to_addr:
            adj_hits.append(cno)
    if len(adj_hits) == 1:
        return adj_hits[0], "matched_by_surname_and_adjuster"

    return None, "ambiguous_or_unmatched"


def load_dataset(data_dir: str | Path, delta_dirs: list[str | Path] | None = None) -> LoadedDataset:
    """Load base dataset (e.g. monday/) and optionally overlay incremental deltas (e.g. wednesday/)."""
    dirs = [Path(data_dir)] + [Path(d) for d in (delta_dirs or [])]
    schema_warnings: list[str] = []

    # Claims export is a full copy each time: use the latest directory's claims-export.csv
    claims: dict[str, ClaimMaster] = {}
    latest_export = dirs[-1] / "claims-export.csv"
    with open(latest_export, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            cno = _resolve_col(row, "claim_no", schema_warnings, latest_export.name).strip()
            raw_opened = _resolve_col(row, "date_opened", schema_warnings, latest_export.name).strip()
            if "/" in raw_opened:
                msg = f"{latest_export.name}: non-ISO MM/DD/YYYY date format detected; parsed via flexible date parser"
                if msg not in schema_warnings:
                    schema_warnings.append(msg)
            opened_dt = parse_flexible_date(raw_opened)
            assert opened_dt is not None
            poc_dt = parse_flexible_date(
                _resolve_col(row, "proof_of_claim_date", schema_warnings, latest_export.name)
            )
            claims[cno] = ClaimMaster(
                claim_no=cno,
                policyholder=_resolve_col(row, "policyholder", schema_warnings, latest_export.name).strip(),
                address=_resolve_col(row, "address", schema_warnings, latest_export.name).strip(),
                loss_type=_resolve_col(row, "loss_type", schema_warnings, latest_export.name).strip(),
                date_opened=opened_dt,
                export_proof_of_claim_date=poc_dt,
                status=_resolve_col(row, "status", schema_warnings, latest_export.name).strip(),
                adjuster=_resolve_col(row, "adjuster", schema_warnings, latest_export.name).strip(),
                dwelling_limit=float(_resolve_col(row, "dwelling_limit", schema_warnings, latest_export.name)),
                contents_limit=float(_resolve_col(row, "contents_limit", schema_warnings, latest_export.name)),
                living_expense_limit=float(_resolve_col(row, "living_expense_limit", schema_warnings, latest_export.name)),
            )

    events_by_claim: dict[str, list[TimelineEvent]] = {c: [] for c in claims}
    payments_by_claim: dict[str, list[dict[str, Any]]] = {c: [] for c in claims}
    docs_by_claim: dict[str, list[dict[str, Any]]] = {c: [] for c in claims}
    emails_by_claim: dict[str, list[dict[str, Any]]] = {c: [] for c in claims}
    notes_by_claim: dict[str, list[dict[str, Any]]] = {c: [] for c in claims}
    calls_by_claim: dict[str, list[dict[str, Any]]] = {c: [] for c in claims}
    security_alerts: list[SecurityAlert] = []
    unlinked_resolutions: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for base in dirs:
        # Adjuster notes
        notes_path = base / "adjuster-notes.csv"
        if notes_path.exists():
            with open(notes_path, newline="", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    rid = row["note_id"].strip()
                    if rid in seen_ids:
                        continue
                    seen_ids.add(rid)
                    cno = row["claim_no"].strip()
                    dt = parse_flexible_date(row["date"])
                    assert dt is not None
                    clean_note, alerts = sanitize_untrusted_text(row["note"], record_id=rid, claim_no=cno)
                    security_alerts.extend(alerts)
                    row["note"] = clean_note
                    row["date"] = dt.isoformat()
                    notes_by_claim[cno].append(row)
                    events_by_claim[cno].append(
                        TimelineEvent(
                            record_id=rid,
                            source_type="note",
                            event_date=dt,
                            timestamp=dt.isoformat(),
                            actor=row["author"].strip(),
                            summary=clean_note,
                            raw_text=clean_note,
                        )
                    )

        # Emails
        emails_path = base / "emails.jsonl"
        if emails_path.exists():
            with open(emails_path, encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    em = json.loads(line)
                    rid = em["id"]
                    if rid in seen_ids:
                        continue
                    seen_ids.add(rid)
                    cno = em.get("claim_no")
                    if not cno:
                        cno, method = _resolve_unlinked_email(em, claims)
                        unlinked_resolutions.append(
                            {"record_id": rid, "resolved_claim_no": cno, "method": method}
                        )
                        em["_was_unlinked"] = True
                        em["_resolution_method"] = method
                    if not cno or cno not in claims:
                        continue
                    em["claim_no"] = cno
                    clean_body, alerts = sanitize_untrusted_text(em["body"], record_id=rid, claim_no=cno)
                    security_alerts.extend(alerts)
                    em["body"] = clean_body
                    emails_by_claim[cno].append(em)
                    dt = parse_flexible_date(em["sent"][:10])
                    assert dt is not None
                    events_by_claim[cno].append(
                        TimelineEvent(
                            record_id=rid,
                            source_type="email",
                            event_date=dt,
                            timestamp=em["sent"],
                            actor=em["from"],
                            summary=f"{em['subject']}: {clean_body}",
                            raw_text=clean_body,
                            metadata={
                                "to": em["to"],
                                "subject": em["subject"],
                                "was_unlinked": em.get("_was_unlinked", False),
                                "direction": "Outgoing"
                                if em["from"].endswith("@claims.example.com")
                                else "Incoming",
                            },
                        )
                    )

        # Calls
        calls_dir = base / "calls"
        if calls_dir.exists():
            for path_str in sorted(glob.glob(str(calls_dir / "*.txt"))):
                p = Path(path_str)
                cid = p.stem
                if cid in seen_ids:
                    continue
                seen_ids.add(cid)
                raw = p.read_text(encoding="utf-8").strip()
                m_claim = re.search(r"Claim:\s*(WF25-\d+)", raw)
                m_date = re.search(r"Date:\s*([A-Za-z]+\s+\d+,\s+\d{4})", raw)
                m_between = re.search(r"Between:\s*(.+)", raw)
                if not m_claim:
                    continue
                cno = m_claim.group(1)
                dt = parse_flexible_date(m_date.group(1)) if m_date else date.min
                assert dt is not None
                clean_raw, alerts = sanitize_untrusted_text(raw, record_id=cid, claim_no=cno)
                security_alerts.extend(alerts)
                rec = {
                    "call_id": cid,
                    "claim_no": cno,
                    "date": dt.isoformat(),
                    "between": m_between.group(1).strip() if m_between else "",
                    "text": clean_raw,
                }
                calls_by_claim[cno].append(rec)
                events_by_claim[cno].append(
                    TimelineEvent(
                        record_id=cid,
                        source_type="call",
                        event_date=dt,
                        timestamp=dt.isoformat(),
                        actor=rec["between"],
                        summary=" / ".join(
                            l.strip() for l in clean_raw.splitlines()[4:] if l.strip()
                        ),
                        raw_text=clean_raw,
                    )
                )

        # Document register + PDFs
        doc_reg = base / "document-register.csv"
        if doc_reg.exists():
            with open(doc_reg, newline="", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    rid = row["doc_id"].strip()
                    if rid in seen_ids:
                        continue
                    seen_ids.add(rid)
                    cno = row["claim_no"].strip()
                    dt = parse_flexible_date(row["date"])
                    assert dt is not None
                    pdf_path = base / row["file"].strip()
                    raw_pdf = _extract_pdf_text(pdf_path) if pdf_path.exists() else ""
                    clean_pdf, alerts = sanitize_untrusted_text(raw_pdf, record_id=rid, claim_no=cno)
                    security_alerts.extend(alerts)
                    row["text"] = clean_pdf
                    row["date"] = dt.isoformat()
                    docs_by_claim[cno].append(row)
                    events_by_claim[cno].append(
                        TimelineEvent(
                            record_id=rid,
                            source_type="document",
                            event_date=dt,
                            timestamp=dt.isoformat(),
                            actor=row["direction"],
                            summary=f"[{row['direction']}] {row['title']}",
                            raw_text=clean_pdf,
                            metadata={"direction": row["direction"], "title": row["title"]},
                        )
                    )

        # Payments ledger
        pay_path = base / "payments-ledger.csv"
        if pay_path.exists():
            with open(pay_path, newline="", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    rid = row["payment_id"].strip()
                    if rid in seen_ids:
                        continue
                    seen_ids.add(rid)
                    cno = row["claim_no"].strip()
                    dt = parse_flexible_date(row["date"])
                    assert dt is not None
                    row["date"] = dt.isoformat()
                    row["amount_float"] = float(row["amount_usd"])
                    payments_by_claim[cno].append(row)
                    amt_str = f"{row['amount_float']:,.2f}"
                    events_by_claim[cno].append(
                        TimelineEvent(
                            record_id=rid,
                            source_type="payment",
                            event_date=dt,
                            timestamp=dt.isoformat(),
                            actor="Finance Ledger",
                            summary=f"{row['coverage']} USD {amt_str} ({row['status']}) — {row['memo']}",
                            raw_text=row["memo"],
                            metadata={
                                "coverage": row["coverage"],
                                "amount": row["amount_float"],
                                "status": row["status"],
                            },
                        )
                    )

    for cno in events_by_claim:
        events_by_claim[cno].sort(key=lambda e: (e.event_date, e.timestamp, e.record_id))

    return LoadedDataset(
        claims=claims,
        events_by_claim=events_by_claim,
        payments_by_claim=payments_by_claim,
        docs_by_claim=docs_by_claim,
        emails_by_claim=emails_by_claim,
        notes_by_claim=notes_by_claim,
        calls_by_claim=calls_by_claim,
        security_alerts=security_alerts,
        unlinked_resolutions=unlinked_resolutions,
        schema_warnings=schema_warnings,
    )


def load_monday_dataset(data_dir: str | Path) -> LoadedDataset:
    """Backward-compatible helper for loading a single snapshot directory."""
    return load_dataset(data_dir)
