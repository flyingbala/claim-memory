"""Export call list (Excel + CSV), timelines, handoffs, drafts, and summary reports."""
from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .models import ClaimAnalysis


def _json_default(obj: Any) -> Any:
    if isinstance(obj, date):
        return obj.isoformat()
    raise TypeError(f"Not JSON serializable: {type(obj)}")


def export_call_list_csv(top20: list[ClaimAnalysis], out_path: Path) -> None:
    headers = [
        "Rank",
        "Claim Number",
        "Policyholder",
        "Priority Tier",
        "Current Adjuster",
        "Reason to Call Today",
        "Deadline or Promise at Stake",
        "Proving Record IDs",
        "Contact / Accessibility Note",
    ]
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(headers)
        for rank, a in enumerate(top20, 1):
            w.writerow(
                [
                    rank,
                    a.claim.claim_no,
                    a.claim.policyholder,
                    a.urgency_tier,
                    a.claim.adjuster,
                    a.call_reason,
                    a.stake_summary,
                    ", ".join(a.proving_record_ids),
                    a.accessibility_note or "Phone call (standard)",
                ]
            )


def export_call_list_xlsx(
    top20: list[ClaimAnalysis],
    all_ranked: list[ClaimAnalysis],
    out_path: Path,
    *,
    as_of: date,
) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Monday Call List (Top 20)"

    NAVY = "1B2A4A"
    SUBHEADER = "E8EEF5"
    P1_FILL = "FDE8E8"
    P2_FILL = "FEF6E4"
    WHITE = "FFFFFF"
    ZEBRA = "F8FAFC"
    BORDER_COLOR = "CBD5E1"

    thin = Side(border_style="thin", color=BORDER_COLOR)
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    ws.merge_cells("A1:I1")
    ws["A1"] = f"Wildfire Claims — Priority Call List ({as_of.strftime('%A, %B %-d, %Y')}) — Top 20 of {len(all_ranked)} Open Claims"
    ws["A1"].font = Font(name="Calibri", size=13, bold=True, color=WHITE)
    ws["A1"].fill = PatternFill("solid", fgColor=NAVY)
    ws["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[1].height = 28

    ws.merge_cells("A2:I2")
    ws["A2"] = (
        "Ordered by acute human harm (medical/life safety, eviction, infant health, housing loss) and missed statutory deadlines / broken promises. "
        "Every row cites proving record IDs. Human adjuster approves all outreach before contact."
    )
    ws["A2"].font = Font(name="Calibri", size=9.5, italic=True, color="334155")
    ws["A2"].fill = PatternFill("solid", fgColor=SUBHEADER)
    ws["A2"].alignment = Alignment(horizontal="left", vertical="center", indent=1, wrap_text=True)
    ws.row_dimensions[2].height = 22

    headers = [
        "Rank",
        "Claim Number",
        "Policyholder",
        "Priority Tier",
        "Assigned Adjuster",
        "Reason to Call Today",
        "Deadline or Promise at Stake",
        "Proving Record IDs",
        "Contact / Accessibility Note",
    ]
    ws.row_dimensions[4].height = 24
    for col_idx, h in enumerate(headers, 1):
        cell = ws.cell(row=4, column=col_idx, value=h)
        cell.font = Font(name="Calibri", size=10, bold=True, color=WHITE)
        cell.fill = PatternFill("solid", fgColor=NAVY)
        cell.alignment = Alignment(horizontal="center" if col_idx in (1, 2, 5) else "left", vertical="center", wrap_text=True)
        cell.border = border

    for idx, a in enumerate(top20, 1):
        row_num = 4 + idx
        is_p1 = a.urgency_tier.startswith("P1")
        row_fill = PatternFill("solid", fgColor=P1_FILL if is_p1 else (P2_FILL if idx % 2 == 1 else WHITE))
        vals = [
            idx,
            a.claim.claim_no,
            a.claim.policyholder,
            a.urgency_tier,
            a.claim.adjuster,
            a.call_reason,
            a.stake_summary,
            ", ".join(a.proving_record_ids),
            a.accessibility_note or "Phone call",
        ]
        for col_idx, val in enumerate(vals, 1):
            c = ws.cell(row=row_num, column=col_idx, value=val)
            c.font = Font(name="Calibri", size=9.5, bold=(col_idx in (1, 2, 3)))
            c.fill = row_fill
            c.border = border
            c.alignment = Alignment(
                horizontal="center" if col_idx in (1, 2) else "left",
                vertical="top",
                wrap_text=True,
            )
        ws.row_dimensions[row_num].height = 46

    widths = [7, 15, 22, 28, 16, 48, 42, 26, 28]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A5"
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True

    ws2 = wb.create_sheet("Watch List & Exclusions")
    ws2.merge_cells("A1:G1")
    ws2["A1"] = "Claims Ranked 21–35 (Upcoming Deadlines Due May 7–17 & Deliberate Exclusions)"
    ws2["A1"].font = Font(name="Calibri", size=12, bold=True, color=WHITE)
    ws2["A1"].fill = PatternFill("solid", fgColor=NAVY)
    ws2.row_dimensions[1].height = 24

    h2 = ["Rank", "Claim Number", "Policyholder", "Status", "Priority Tier", "Upcoming Deadline / Note", "Proving Record IDs"]
    for col_idx, h in enumerate(h2, 1):
        cell = ws2.cell(row=3, column=col_idx, value=h)
        cell.font = Font(name="Calibri", size=10, bold=True, color=WHITE)
        cell.fill = PatternFill("solid", fgColor=NAVY)
        cell.border = border

    for idx, a in enumerate(all_ranked[20:35], 21):
        r = 3 + (idx - 20)
        note = a.stake_summary
        if a.claim.claim_no == "WF25-10671":
            note = "Paid in full ($1,204,000, PAY-0007). Loud escalation email E-0088 (May 2) due May 17 — intentionally below silent urgent families."
        vals = [idx, a.claim.claim_no, a.claim.policyholder, a.claim.status, a.urgency_tier, note, ", ".join(a.proving_record_ids)]
        for col_idx, val in enumerate(vals, 1):
            c = ws2.cell(row=r, column=col_idx, value=val)
            c.font = Font(name="Calibri", size=9.5)
            c.fill = PatternFill("solid", fgColor=ZEBRA if r % 2 == 0 else WHITE)
            c.border = border
            c.alignment = Alignment(vertical="top", wrap_text=True)
        ws2.row_dimensions[r].height = 30

    for i, w in enumerate([7, 15, 22, 18, 26, 52, 24], 1):
        ws2.column_dimensions[get_column_letter(i)].width = w
    ws2.freeze_panes = "A4"

    wb.save(out_path)


def write_all_outputs(
    ranked: list[ClaimAnalysis],
    *,
    out_dir: Path,
    as_of: date,
    drafts: list[dict],
    security_alerts: list[dict],
    unlinked_resolutions: list[dict],
    handoff_renderer,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "timelines").mkdir(exist_ok=True)
    (out_dir / "handoffs").mkdir(exist_ok=True)

    top20 = ranked[:20]
    export_call_list_csv(top20, out_dir / "call_list.csv")
    export_call_list_xlsx(top20, ranked, out_dir / "call_list.xlsx", as_of=as_of)

    for a in ranked:
        (out_dir / "timelines" / f"{a.claim.claim_no}.json").write_text(
            json.dumps(a.to_dict(), indent=2, default=_json_default),
            encoding="utf-8",
        )
        (out_dir / "handoffs" / f"{a.claim.claim_no}.md").write_text(
            handoff_renderer(a),
            encoding="utf-8",
        )

    (out_dir / "draft_outreach_queue.json").write_text(
        json.dumps(drafts, indent=2, default=_json_default),
        encoding="utf-8",
    )
    (out_dir / "security_alerts.json").write_text(
        json.dumps(security_alerts, indent=2, default=_json_default),
        encoding="utf-8",
    )

    summary = {
        "as_of": as_of.isoformat(),
        "total_claims": len(ranked),
        "p1_critical": sum(1 for a in ranked if a.urgency_tier.startswith("P1")),
        "p2_missed_deadlines": sum(1 for a in ranked if a.urgency_tier.startswith("P2")),
        "p3_upcoming_watch": sum(1 for a in ranked if a.urgency_tier.startswith("P3")),
        "p4_routine": sum(1 for a in ranked if a.urgency_tier.startswith("P4")),
        "total_conflicts": sum(len(a.conflicts) for a in ranked),
        "total_security_alerts": len(security_alerts),
        "unlinked_resolutions": unlinked_resolutions,
        "top_20_claim_numbers": [a.claim.claim_no for a in top20],
    }
    (out_dir / "summary_report.json").write_text(
        json.dumps(summary, indent=2, default=_json_default),
        encoding="utf-8",
    )
