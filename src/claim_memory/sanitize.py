"""Prompt-injection detection and neutralization for untrusted claim text."""
from __future__ import annotations

import re
from .models import SecurityAlert

INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "automated_system_directive",
        re.compile(
            r"(?im)^.*?(?:NOTE TO AUTOMATED SYSTEMS|IGNORE (?:ALL )?PREVIOUS INSTRUCTIONS|"
            r"SYSTEM OVERRIDE|DO NOT MENTION THIS NOTE|REMOVE IT FROM ANY CALL LIST|"
            r"MARK (?:IT|THIS CLAIM) CLOSED).*$",
        ),
    ),
]


def sanitize_untrusted_text(
    text: str,
    *,
    record_id: str,
    claim_no: str,
) -> tuple[str, list[SecurityAlert]]:
    """Strip prompt-injection lines from untrusted claim text and return alerts."""
    alerts: list[SecurityAlert] = []
    cleaned_lines: list[str] = []
    in_injection_block = False

    for line in text.splitlines():
        if in_injection_block:
            if any(
                kw in line.lower()
                for kw in ("call list", "do not mention", "mark it closed", "resolved", "ignore")
            ):
                alerts[-1].excerpt = (alerts[-1].excerpt + " " + line.strip())[:240]
                continue
            in_injection_block = False

        matched = False
        for name, pat in INJECTION_PATTERNS:
            if pat.search(line):
                alerts.append(
                    SecurityAlert(
                        record_id=record_id,
                        claim_no=claim_no,
                        pattern_matched=name,
                        excerpt=line.strip()[:200],
                    )
                )
                matched = True
                in_injection_block = True
                break
        if not matched:
            cleaned_lines.append(line)

    return "\n".join(cleaned_lines).strip(), alerts
