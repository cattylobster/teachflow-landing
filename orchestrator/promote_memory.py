#!/usr/bin/env python3
"""
promote_memory.py — lightweight, inspectable memory promotion helper.

Scans recent daily memory files (memory/YYYY-MM-DD.md), identifies candidate
durable lessons using simple heuristics, and produces a structured suggestion
report for promotion.

Promotion destinations:
  root_memory    — root MEMORY.md (main-session only; personal/durable lessons)
  shared_context — shared/context/ (cross-agent operational facts/rules)
  skip           — too ephemeral or task-specific to promote

Privacy/safety invariants:
  - Root MEMORY.md is NEVER read or auto-edited (RULE-004).
  - --apply mode only writes to shared/context/ (never to MEMORY.md).
  - Default mode is report/dry-run only — no file modifications.
  - All candidates are shown in the report before any write occurs.

Usage:
    python orchestrator/promote_memory.py               # report, last 7 days
    python orchestrator/promote_memory.py --days 3      # report, last 3 days
    python orchestrator/promote_memory.py --apply       # apply shared_context promotions
    python orchestrator/promote_memory.py --output PATH # write report to file
"""

import argparse
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Literal

WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MEMORY_DIR = os.path.join(WORKSPACE, "memory")
SHARED_CONTEXT_DIR = os.path.join(WORKSPACE, "shared", "context")

# Root MEMORY.md path — this tool never reads or writes it (RULE-004).
# Stored here for documentation and safety assertion purposes only.
_ROOT_MEMORY_PATH = os.path.normpath(os.path.join(WORKSPACE, "MEMORY.md"))

Destination = Literal["root_memory", "shared_context", "skip"]


@dataclass
class Candidate:
    date: str
    section: str
    content: str
    destination: Destination
    reason: str
    confidence: float  # 0.0–1.0


@dataclass
class ScanResult:
    date: str
    path: str
    candidates: list = field(default_factory=list)  # list[Candidate]
    error: str = ""


# ---------------------------------------------------------------------------
# Heuristic patterns
# ---------------------------------------------------------------------------

# Section headings that suggest cross-agent infrastructure/operational facts
_SHARED_CONTEXT_SECTION_PATTERNS = [
    r"network",
    r"notify",
    r"gateway",
    r"fix(ed)?",
    r"port",
    r"bind",
    r"infrastructure",
    r"infra",
    r"config",
    r"cron",
    r"rule[-\s]?\d+",
]

# Section headings that suggest personal/durable root_memory content
_ROOT_MEMORY_SECTION_PATTERNS = [
    r"durable",
    r"operational standards?",
    r"preference",
    r"self.?model",
    r"delegation rule",
]

# Line-level signals suggesting shared_context (concrete operational facts)
_SHARED_CONTEXT_LINE_SIGNALS = [
    r"\bRULE-\d+\b",
    r"\b(gateway|loopback|bind|socket)\b",
    r"\b(cron|daemon|pid)\b",
    r"openclaw\.json",
    r"\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}",  # IP address
    r"ws://",
    r":\d{4,5}\b",  # port number
]

# Line-level signals suggesting root_memory (personal/behavioral)
_ROOT_MEMORY_LINE_SIGNALS = [
    r"\bshahjalal\b",
    r"\b(user|he|his)\s+(wants|confirmed|prefer|asked|said)\b",
    r"\b(never|always|strictly|must|do not|do NOT)\b",
    r"\b(durable|lesson|insight|preference)\b",
]

# Signals indicating ephemeral/task-specific content (skip candidates)
_SKIP_SIGNALS = [
    r"\b(today|yesterday|this week|this morning)\b",
    r"\b(task closed|completed|done|finished)\b",
    r"^#{1,3} (session summary|key interactions|project updates)",
]


def _matches_any(text: str, patterns: list, flags: int = re.IGNORECASE) -> bool:
    return any(re.search(p, text, flags) for p in patterns)


def _count_signals(text: str, patterns: list) -> int:
    return sum(1 for p in patterns if re.search(p, text, re.IGNORECASE))


def classify_destination(
    section_heading: str, content: str
) -> tuple:
    """
    Classify a candidate's promotion destination.
    Returns (destination, reason, confidence).

    Never reads root MEMORY.md — classification is purely text-based.
    """
    heading = section_heading.lower()
    full_text = f"{section_heading}\n{content}"

    # Score shared_context signals
    shared_score = 0
    if _matches_any(heading, _SHARED_CONTEXT_SECTION_PATTERNS):
        shared_score += 3
    shared_score += _count_signals(content, _SHARED_CONTEXT_LINE_SIGNALS)

    # Score root_memory signals
    root_score = 0
    if _matches_any(heading, _ROOT_MEMORY_SECTION_PATTERNS):
        root_score += 3
    root_score += _count_signals(content, _ROOT_MEMORY_LINE_SIGNALS)

    # Score skip signals
    skip_score = _count_signals(full_text, _SKIP_SIGNALS)

    # Short content with no signals → skip
    if len(content.strip()) < 40:
        return "skip", "content too short to classify", 0.3

    # Skip wins if strong ephemeral signal and neither other category is strong
    if skip_score >= 2 and root_score <= 1 and shared_score <= 1:
        return "skip", f"ephemeral content signals (skip_score={skip_score})", 0.7

    # Shared context wins with concrete operational signal
    if shared_score > root_score and shared_score >= 2:
        conf = min(0.5 + 0.1 * shared_score, 0.95)
        return (
            "shared_context",
            f"infrastructure/operational signals (score={shared_score})",
            conf,
        )

    # Root memory wins if any personal/durable signal
    if root_score > 0:
        conf = min(0.4 + 0.1 * root_score, 0.95)
        return (
            "root_memory",
            f"personal/durable lesson signals (score={root_score})",
            conf,
        )

    return "skip", "no strong promotion signal", 0.3


def extract_candidates(text: str, date_str: str, path: str) -> list:
    """
    Extract promotion candidates from a daily memory file.
    Splits the file on markdown headings (##, ###) and scores each section.
    Returns list[Candidate].
    """
    candidates = []

    # Split on headings — re.split with a capture group includes the delimiters
    parts = re.split(r"(?m)^(#{1,3} .+)$", text)

    current_heading = f"(preamble {date_str})"
    current_content_parts = []

    def flush_section(heading: str, content_parts: list) -> None:
        content = "\n".join(content_parts).strip()
        if not content or len(content) < 20:
            return
        dest, reason, conf = classify_destination(heading, content)
        candidates.append(
            Candidate(
                date=date_str,
                section=heading,
                content=content,
                destination=dest,
                reason=reason,
                confidence=conf,
            )
        )

    for part in parts:
        part_stripped = part.strip()
        if not part_stripped:
            continue
        if re.match(r"^#{1,3} ", part_stripped):
            flush_section(current_heading, current_content_parts)
            current_heading = part_stripped
            current_content_parts = []
        else:
            current_content_parts.append(part_stripped)

    flush_section(current_heading, current_content_parts)
    return candidates


# ---------------------------------------------------------------------------
# File scanning
# ---------------------------------------------------------------------------


def daily_file_path(d: date) -> str:
    return os.path.join(MEMORY_DIR, f"{d.isoformat()}.md")


def scan_daily_files(days: int = 7) -> list:
    """
    Scan the last `days` daily memory files.
    Returns list[ScanResult].
    Never reads root MEMORY.md.
    """
    today = date.today()
    results = []

    for offset in range(days):
        d = today - timedelta(days=offset)
        path = daily_file_path(d)
        date_str = d.isoformat()

        if not os.path.exists(path):
            continue

        # Safety assertion: daily memory files must not be root MEMORY.md
        assert os.path.normpath(path) != _ROOT_MEMORY_PATH, (
            f"SAFETY: scan_daily_files attempted to read root MEMORY.md — aborted (RULE-004)"
        )

        try:
            with open(path) as f:
                text = f.read()
            candidates = extract_candidates(text, date_str, path)
            results.append(
                ScanResult(date=date_str, path=path, candidates=candidates)
            )
        except OSError as exc:
            results.append(ScanResult(date=date_str, path=path, error=str(exc)))

    return results


# ---------------------------------------------------------------------------
# Report generation
# ---------------------------------------------------------------------------


def generate_report(results: list, days: int) -> str:
    """Generate a structured markdown promotion report."""
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    all_candidates = [c for r in results for c in r.candidates]
    root_memory_cands = [c for c in all_candidates if c.destination == "root_memory"]
    shared_context_cands = [c for c in all_candidates if c.destination == "shared_context"]
    skip_cands = [c for c in all_candidates if c.destination == "skip"]

    lines = [
        "# Memory Promotion Report",
        "",
        f"Generated: {timestamp}  ",
        f"Window: last {days} days  ",
        f"Files scanned: {len(results)}  ",
        "",
        "---",
        "",
        "## Privacy/Safety Notes",
        "",
        "- Root `MEMORY.md` is NOT read or written by this tool (RULE-004).",
        "- This report is suggestion-only. No files are modified in default mode.",
        "- Use `--apply` to write `shared_context` candidates to `shared/context/`.",
        "  Root `MEMORY.md` candidates require **manual review** — never auto-applied.",
        "",
        "---",
        "",
        "## Summary",
        "",
        "| Destination | Count |",
        "|---|---|",
        f"| `root_memory` (manual promotion required) | {len(root_memory_cands)} |",
        f"| `shared_context` (apply-eligible) | {len(shared_context_cands)} |",
        f"| `skip` (ephemeral) | {len(skip_cands)} |",
        f"| **Total candidates** | **{len(all_candidates)}** |",
        "",
        "---",
        "",
        "## Candidates → `root MEMORY.md`",
        "",
        "> Requires **manual review** by the main session.",
        "> Root MEMORY.md is main-session only — never auto-edited (RULE-004).",
        "",
    ]

    if root_memory_cands:
        for c in root_memory_cands:
            snippet = c.content[:500] + ("..." if len(c.content) > 500 else "")
            lines += [
                f"### [{c.date}] {c.section}",
                "",
                f"**Confidence:** {c.confidence:.0%}  ",
                f"**Reason:** {c.reason}  ",
                "",
                "```",
                snippet,
                "```",
                "",
            ]
    else:
        lines += ["> No `root_memory` candidates found.", ""]

    lines += ["---", ""]

    lines += [
        "## Candidates → `shared/context/`",
        "",
        "> Apply-eligible. Use `--apply` to write to `shared/context/PROMOTED-<date>.md`.",
        "",
    ]

    if shared_context_cands:
        for c in shared_context_cands:
            snippet = c.content[:500] + ("..." if len(c.content) > 500 else "")
            lines += [
                f"### [{c.date}] {c.section}",
                "",
                f"**Confidence:** {c.confidence:.0%}  ",
                f"**Reason:** {c.reason}  ",
                "",
                "```",
                snippet,
                "```",
                "",
            ]
    else:
        lines += ["> No `shared_context` candidates found.", ""]

    lines += ["---", ""]

    lines += [
        "## Files Scanned",
        "",
    ]
    for r in results:
        rel = os.path.relpath(r.path, WORKSPACE)
        if r.error:
            lines.append(f"- `{rel}` — ERROR: {r.error}")
        else:
            n_root = sum(1 for c in r.candidates if c.destination == "root_memory")
            n_shared = sum(1 for c in r.candidates if c.destination == "shared_context")
            n_skip = sum(1 for c in r.candidates if c.destination == "skip")
            lines.append(
                f"- `{rel}` — {len(r.candidates)} candidates "
                f"(root_memory={n_root}, shared_context={n_shared}, skip={n_skip})"
            )

    lines += [""]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Apply mode — shared/context only
# ---------------------------------------------------------------------------


def apply_shared_context(results: list, dry_run: bool = False) -> list:
    """
    Write shared_context candidates to shared/context/PROMOTED-<date>.md.

    Safety invariants:
    - Never writes to root MEMORY.md.
    - Only promotes candidates classified as shared_context.
    - dry_run=True returns the would-be output path without writing anything.

    Returns list of written paths (or would-be paths in dry_run mode).
    """
    today_str = date.today().isoformat()
    output_path = os.path.join(SHARED_CONTEXT_DIR, f"PROMOTED-{today_str}.md")

    shared_candidates = [
        c for r in results for c in r.candidates if c.destination == "shared_context"
    ]

    if not shared_candidates:
        return []

    # Safety: assert output path is not root MEMORY.md
    assert os.path.normpath(output_path) != _ROOT_MEMORY_PATH, (
        "SAFETY: apply_shared_context attempted to write root MEMORY.md — aborted (RULE-004)"
    )

    lines = [
        f"# Promoted Memory — {today_str}",
        "",
        "Auto-promoted from daily memory files by `promote_memory.py`.",
        "Review before relying on these entries in cross-agent workflows.",
        "",
        "---",
        "",
    ]

    for c in shared_candidates:
        lines += [
            f"## [{c.date}] {c.section}",
            "",
            f"*Confidence: {c.confidence:.0%} | Reason: {c.reason}*",
            "",
            c.content,
            "",
            "---",
            "",
        ]

    content = "\n".join(lines)

    if not dry_run:
        os.makedirs(SHARED_CONTEXT_DIR, exist_ok=True)
        with open(output_path, "w") as f:
            f.write(content)

    return [output_path]


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Scan recent daily memory files and suggest durable promotions."
    )
    parser.add_argument(
        "--days",
        type=int,
        default=7,
        help="Number of recent days to scan (default: 7)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help=(
            "Apply shared_context promotions (writes to shared/context/). "
            "Root MEMORY.md candidates are NEVER auto-applied."
        ),
    )
    parser.add_argument(
        "--output",
        default="",
        help="Write report to this file path (default: print to stdout)",
    )
    args = parser.parse_args()

    results = scan_daily_files(days=args.days)
    report = generate_report(results, days=args.days)

    if args.output:
        out_path = args.output
        if not os.path.isabs(out_path):
            out_path = os.path.join(WORKSPACE, out_path)
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, "w") as f:
            f.write(report)
        print(f"Report written to: {out_path}")
    else:
        print(report)

    if args.apply:
        written = apply_shared_context(results, dry_run=False)
        if written:
            for p in written:
                print(f"Shared context promoted: {p}")
        else:
            print("No shared_context candidates to apply.")


if __name__ == "__main__":
    main()
