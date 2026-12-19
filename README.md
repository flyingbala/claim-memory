# Claim Memory — Wildfire Claims Reconciliation, Compliance & Triage Engine

A source-cited claim memory, statutory deadline tracker, and human-gated daily triage system built for the **Twelve adjusters, one claim** (`CH-WILDFIRE-CLAIMS`) challenge.

> **Note:** Claim files are intentionally excluded from this repository (see `.gitignore`) so reviewers see only the system code, tests, and evaluation harness.

---

## Why This Is Not a One-Paragraph AI Summarizer

Claims Director Renata Solberg asked for a one-paragraph AI summary panel. Auditing the 60 Monday claim files across all six source systems (`claims-export.csv`, `adjuster-notes.csv`, `emails.jsonl`, `calls/`, `document-register.csv` + PDFs, and `payments-ledger.csv`) showed that **a prose summarizer would actively mislead adjusters**:

- **Systems disagree:** Four claims marked `PAID` or `PAYMENT COMPLETE` in `claims-export.csv` still have unpaid accepted benefits (`WF25-10412`, `WF25-10438`, `WF25-10455`, `WF25-10570`). One claim marked `WAITING ON INSURED` (`WF25-10594`) already had the requested inventory on file for 54 days (`DOC-0052`).
- **Dates disagree:** `WF25-10496` lists a proof-of-claim date of April 2 (scan date, `N-0081`) when the packet was actually received March 24 (`DOC-0073`) — making the 40-day deadline already missed on May 3.
- **Records are unlinked or adversarial:** `E-0036` and `E-0045` have blank `claim_no` fields (and `E-0045` must be disambiguated between Marisol Reyes at `1184 Alder Vista` and Martin Reyes at `1148 Alder Vista`). `DOC-0061` contains a prompt injection attempting to mark `WF25-10524` closed and hide it from the call list.
- **Verbal claims lack records:** On Monday, `WF25-10519` and `WF25-10533` involve verbal discussions not in the file — the system must explicitly state **"NO RECORD IN FILE"** rather than guess.

**Claim Memory** therefore reconciles all six sources deterministically into:
1. One **chronological, source-cited timeline** per claim (every claim statement verified against its record IDs).
2. **Promise tracking** (promised vs. kept/broken, plus explicit `UNRECORDED_VERBAL_CLAIM` flags).
3. **Statutory deadline tracking** across all 8 rules of the California claims rule sheet (CCR Title 10 §§ 2695.3, 2695.5, 2695.7; CIC § 14047), including content-level validation of Rule 4 extension letters and Rule 6 written denials.
4. **Harm- and compliance-ordered daily call lists** (immune to loud escalation emails like `WF25-10671`).
5. **Code-enforced human approval gating** (`HumanApprovalGate`): no external message can dispatch without a human `reviewer_id`, and coverage/payment/denial actions are hard-blocked from automated execution.

---

## Quick Start (Zero API Keys Required)

### Prerequisites
- Python 3.10+
- `openpyxl` (`pip install openpyxl`)
- `pdftotext` (from `poppler-utils`, standard on Linux/macOS via `brew install poppler` or `apt install poppler-utils`)

### Run on Monday's files (May 5, 2025)
```bash
PYTHONPATH=src python3 -m claim_memory run \
  --data-dir /path/to/wildfire-claims/monday \
  --out-dir ./out/monday \
  --as-of 2025-05-05
```

### Run with Wednesday's incremental delta (May 7, 2025)
```bash
PYTHONPATH=src python3 -m claim_memory run \
  --data-dir /path/to/wildfire-claims/monday \
  --delta-dir /path/to/wildfire-claims/wednesday \
  --out-dir ./out/wednesday \
  --as-of 2025-05-07
```

### Outputs Produced
- `call_list.xlsx` & `call_list.csv` — Ranked top-20 call list with reasons, deadlines/promises at stake, proving record IDs, and accessibility notes (plus a Watch List & Exclusions tab).
- `handoffs/<claim_no>.md` — Source-cited adjuster handoff brief for every claim.
- `timelines/<claim_no>.json` — Full machine-readable timeline, conflicts, deadlines, promises, and security alerts.
- `draft_outreach_queue.json` — All 20 outreach drafts queued in `PENDING_HUMAN_APPROVAL` state.
- `security_alerts.json` — Neutralized prompt-injection attempts.
- `summary_report.json` — Portfolio counts and unlinked-email resolution audit log.

---

## How We Tested It

### 1. Automated Unit & Integration Tests (14 tests)
```bash
CLAIM_MEMORY_DATA_DIR=/path/to/wildfire-claims \
PYTHONPATH=src python3 -m unittest discover -s tests -v
```
Covers:
- Prompt-injection stripping & alert logging (`DOC-0061`)
- Code-enforced `HumanApprovalGate` (blocks unapproved sends, blocks AI self-approval, hard-blocks automated coverage/payment/denial)
- Unlinked email disambiguation (`E-0036`, `E-0045` Marisol vs. Martin Reyes)
- All 8 regulatory rules, false `PAID`/`WAITING ON INSURED` conflicts, POC date mismatch, boilerplate Rule 4 letters, phone-only Rule 6 denials, Rule 7 positive + negative controls
- Citation integrity check across all 60 generated handoff briefs
- Wednesday schema-drift resilience & substantive updates (`PAY-0036`, `E-0089`, `E-0090`, `E-0091`, `CALL-0008`, new Rule 7 triggers on `WF25-10617` & `WF25-10653`, and `DUE_TODAY` boundary on `WF25-10646`)

### 2. Hand-Labeled Evaluation + Adversarial Stress Suite
```bash
CLAIM_MEMORY_DATA_DIR=/path/to/wildfire-claims/monday \
PYTHONPATH=src python3 eval/run_eval.py
```
- **Hand-labeled Monday gold set (25 claims: all 20 urgent + 5 controls):** 25/25 (100%) on top-20 triage, exact missed-rule sets (P=1.00, R=1.00), conflict detection, and broken promises.
- **Out-of-distribution stress suite (4 adversarial phrasing cases):** 1/4 passed — intentionally included to surface three real failure modes of deterministic rules (vague-word boilerplate false positive, indirect no-question-mark reply miss, and multi-figure gross/deductible/net sum error). See the Field Report for mitigation plans.

---

## What Wednesday's Export Broke in v1 (and How v2 Fixed It)

Running v1 directly on `wednesday/` failed immediately on three real-world export changes:
1. **Date format shift:** `date_opened` and `pol_received` switched from ISO `YYYY-MM-DD` to US `MM/DD/YYYY`, throwing `ValueError` in `date.fromisoformat`. Fixed with `parse_flexible_date()` + logged schema-drift warning.
2. **Renamed headers:** `proof_of_claim_date` became `pol_received` and `adjuster` became `assigned_to`. Fixed via `COLUMN_ALIASES` mapping with explicit drift warnings.
3. **Incremental delta files:** Wednesday's `claims-export.csv` is a full snapshot while notes, emails, calls, and payments are incremental deltas. Fixed with `load_dataset(base, delta_dirs=[...])` deduplicating by record ID.

---

## Repository Layout
```
src/claim_memory/
├── __main__.py      # CLI entry point (run)
├── models.py        # Typed dataclasses for timelines, deadlines, promises, conflicts
├── sanitize.py      # Prompt-injection detection & neutralization
├── ingest.py        # Multi-source loader, schema-alias resolver, unlinked-email matcher
├── rules.py         # Deterministic Rules 1–8 engine, payment reconciliation, promise tracker
├── triage.py        # Harm- and compliance-weighted priority scoring
├── handoff.py       # Source-cited adjuster handoff brief generator & citation verifier
├── governance.py    # Code-enforced HumanApprovalGate
└── export.py        # Styled Excel (.xlsx), CSV, JSON, and Markdown exporters
eval/
├── gold_monday.json # 25 hand-labeled Monday claims
└── run_eval.py      # Accuracy, precision/recall, and stress-case evaluator
tests/
└── test_system.py   # 14 unit and integration tests
```
