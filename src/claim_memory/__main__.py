"""CLI entry point for Claim Memory."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import date
from pathlib import Path

from .export import write_all_outputs
from .governance import HumanApprovalGate
from .handoff import queue_outreach_drafts, render_handoff_markdown
from .ingest import load_dataset
from .rules import analyze_claim
from .triage import score_and_rank_claims


def run_pipeline(
    data_dir: Path,
    out_dir: Path,
    as_of: date,
    delta_dirs: list[Path] | None = None,
) -> tuple[list, list[str]]:
    dataset = load_dataset(data_dir, delta_dirs=delta_dirs)
    analyses = [analyze_claim(c, dataset, as_of=as_of) for c in dataset.claims.values()]
    ranked = score_and_rank_claims(analyses)

    gate = HumanApprovalGate()
    drafts = queue_outreach_drafts(ranked[:20], gate)

    write_all_outputs(
        ranked,
        out_dir=out_dir,
        as_of=as_of,
        drafts=drafts,
        security_alerts=[asdict(sa) for sa in dataset.security_alerts],
        unlinked_resolutions=dataset.unlinked_resolutions,
        handoff_renderer=render_handoff_markdown,
    )
    return ranked, dataset.schema_warnings


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="claim-memory",
        description="Reconcile wildfire claim files, track legal deadlines, and rank daily call lists.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="Run full analysis pipeline on a claims directory.")
    p_run.add_argument("--data-dir", type=Path, required=True, help="Path to base monday/ claim files")
    p_run.add_argument("--delta-dir", type=Path, action="append", default=[], help="Optional incremental delta directory (e.g. wednesday/)")
    p_run.add_argument("--out-dir", type=Path, required=True, help="Output directory for call list, timelines, handoffs")
    p_run.add_argument("--as-of", type=str, default="2025-05-05", help="Evaluation date YYYY-MM-DD")

    args = parser.parse_args()
    if args.cmd == "run":
        as_of = date.fromisoformat(args.as_of)
        ranked, warnings = run_pipeline(args.data_dir, args.out_dir, as_of, delta_dirs=args.delta_dir)
        print(f"Analyzed {len(ranked)} claims as of {as_of}. Outputs written to {args.out_dir}")
        if warnings:
            print("\nSchema-drift warnings handled:")
            for w in warnings:
                print(f"  - {w}")
        print("\nTop 20 Call List:")
        for i, a in enumerate(ranked[:20], 1):
            print(f"{i:2d}. {a.claim.claim_no} | {a.claim.policyholder:22s} | {a.urgency_score:6.1f} | {a.urgency_tier[:2]} | {a.stake_summary[:85]}")


if __name__ == "__main__":
    main()
