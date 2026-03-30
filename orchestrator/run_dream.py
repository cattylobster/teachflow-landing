#!/usr/bin/env python3
"""
run_dream.py — 4-phase auto-dream memory consolidation runner.

Implements the dream cycle defined in dream.md:
  Phase 1 (Orient):      Index active daily memory files + MEMORY.md metadata.
  Phase 2 (Gather):      Extract recurring themes, operational rules, project state.
  Phase 3 (Consolidate): Synthesize a structured report of patterns and decisions.
  Phase 4 (Prune):       Suggest stale/noisy items — no destructive edits.

Output: structured markdown (or JSON) report written to memory/ or exports/.

Privacy/safety invariants:
  - Root MEMORY.md content is NEVER included in shared/exported output (RULE-004).
  - orient() reads MEMORY.md only for metadata (line_count, size) — not content.
  - Only daily memory files (memory/YYYY-MM-DD.md) are parsed for content.
  - Prune suggestions are advisory only — no files are modified or deleted.
  - No silent destructive edits of any kind.

Usage:
    python orchestrator/run_dream.py                          # full cycle, last 7 days
    python orchestrator/run_dream.py --days 14               # wider window
    python orchestrator/run_dream.py --output exports/       # write to exports/
    python orchestrator/run_dream.py --dry-run               # print without writing
    python orchestrator/run_dream.py --json                  # JSON output
"""

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Optional

WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MEMORY_DIR = os.path.join(WORKSPACE, "memory")

# Root MEMORY.md — metadata only; content is never written to report output (RULE-004).
_ROOT_MEMORY_PATH = os.path.normpath(os.path.join(WORKSPACE, "MEMORY.md"))

# ---------------------------------------------------------------------------
# Theme detection patterns
# ---------------------------------------------------------------------------

_THEME_PATTERNS = {
    "operational_rules": [
        r"\b(never|always|must|strictly)\b",
        r"\bRULE[-\s]?\d+\b",
        r"\b(do not|do NOT)\b",
    ],
    "user_preferences": [
        r"\bshahjalal\b",
        r"\b(user|he|his)\s+(wants|prefers|confirmed|asked)\b",
        r"\bpreference\b",
    ],
    "infrastructure": [
        r"\b(gateway|cron|port|bind|socket|loopback|daemon)\b",
        r"openclaw",
        r"\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}",
    ],
    "project_milestones": [
        r"\b(complete[d]?|done|finished|closed|resolved)\b",
        r"\b(launch|deploy|commit|merge|ship)\b",
    ],
    "research_signals": [
        r"\b(iran|geopolit|news|headline|bbc)\b",
        r"\b(analysis|synthesis|pattern|signal)\b",
    ],
    "engineering": [
        r"\b(code|test|refactor|bug|fix|pytest|function|class)\b",
        r"\b(python|sqlite|json|import|module)\b",
    ],
    "memory_system": [
        r"\b(memory|dream|consolidat|promot)\b",
        r"\bMEMORY\.md\b",
        r"\bdaily (memory|log|file)\b",
    ],
}

# Patterns that suggest content may be stale/ephemeral
_STALE_PATTERNS = [
    r"\bU21\b",
    r"\bmaze competition\b",
    r"\binstagram\b",
    r"\bcharger\b",
    r"\bvetro\b",
    r"\bthursday[,.]?\s*(march)?\s*27\b",
    r"\bprofessor simon\b",
    r"\binternship\b",
    r"\bthis week\b",
    r"\byesterday\b",
    r"\btoday\b",
]


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass
class MemoryFile:
    date: str
    path: str
    line_count: int
    themes: dict = field(default_factory=dict)
    sections: list = field(default_factory=list)
    stale_signals: list = field(default_factory=list)
    error: str = ""


@dataclass
class DreamReport:
    generated_at: str
    window_days: int
    files_found: int
    orient: dict = field(default_factory=dict)
    gather: dict = field(default_factory=dict)
    consolidate: dict = field(default_factory=dict)
    prune: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Phase 1 — Orient
# ---------------------------------------------------------------------------


def orient(days: int) -> tuple:
    """
    Index all active daily memory files and MEMORY.md metadata.

    Root MEMORY.md:
      - Only metadata is collected (line_count, size_bytes).
      - Content is never read into the report or passed to shared output.

    Returns (memory_files: list[MemoryFile], metadata: dict).
    """
    today = date.today()
    memory_files = []

    for offset in range(days):
        d = today - timedelta(days=offset)
        path = os.path.join(MEMORY_DIR, f"{d.isoformat()}.md")
        date_str = d.isoformat()

        if not os.path.exists(path):
            continue

        try:
            with open(path) as f:
                text = f.read()

            lines = text.splitlines()
            sections = [ln.strip() for ln in lines if re.match(r"^#{1,3} ", ln)]

            # Count theme signal matches
            themes = {}
            for theme, patterns in _THEME_PATTERNS.items():
                count = sum(
                    len(re.findall(p, text, re.IGNORECASE)) for p in patterns
                )
                if count > 0:
                    themes[theme] = count

            # Detect stale reference patterns
            stale_found = []
            for p in _STALE_PATTERNS:
                m = re.search(p, text, re.IGNORECASE)
                if m:
                    stale_found.append(m.group(0))

            memory_files.append(
                MemoryFile(
                    date=date_str,
                    path=path,
                    line_count=len(lines),
                    themes=themes,
                    sections=sections,
                    stale_signals=stale_found,
                )
            )
        except OSError as exc:
            memory_files.append(
                MemoryFile(date=date_str, path=path, line_count=0, error=str(exc))
            )

    # Root MEMORY.md — metadata only, content excluded from output (RULE-004)
    root_meta: dict = {}
    if os.path.exists(_ROOT_MEMORY_PATH):
        stat = os.stat(_ROOT_MEMORY_PATH)
        try:
            with open(_ROOT_MEMORY_PATH) as f:
                root_line_count = len(f.read().splitlines())
            root_meta = {
                "exists": True,
                "line_count": root_line_count,
                "size_bytes": stat.st_size,
                "note": "Content not included in report — RULE-004 (main-session only)",
            }
        except OSError:
            root_meta = {
                "exists": True,
                "size_bytes": stat.st_size,
                "note": "Content not included in report — RULE-004",
            }
    else:
        root_meta = {"exists": False}

    metadata = {
        "daily_files_found": len(memory_files),
        "date_range": {
            "from": (today - timedelta(days=days - 1)).isoformat(),
            "to": today.isoformat(),
        },
        "root_memory_metadata": root_meta,
    }

    return memory_files, metadata


# ---------------------------------------------------------------------------
# Phase 2 — Gather Signal
# ---------------------------------------------------------------------------


def gather_signal(memory_files: list) -> dict:
    """
    Extract recurring themes, operational rules, and project state from daily files.
    Returns a structured signal dict.
    """
    # Aggregate theme counts across all files
    theme_totals: Counter = Counter()
    for mf in memory_files:
        theme_totals.update(mf.themes)

    # Which dates each theme appears in
    theme_by_file: dict = defaultdict(list)
    for mf in memory_files:
        for theme in mf.themes:
            theme_by_file[theme].append(mf.date)

    # Themes in 2+ files are "recurring"
    recurring_themes = {
        theme: dates for theme, dates in theme_by_file.items() if len(dates) >= 2
    }

    # Collect all section headings
    all_sections = []
    for mf in memory_files:
        for s in mf.sections:
            all_sections.append({"date": mf.date, "section": s})

    # Collect stale signals
    all_stale = []
    for mf in memory_files:
        for sig in mf.stale_signals:
            all_stale.append({"date": mf.date, "signal": sig})

    # Sections with durable/operational keywords
    durable_sections = [
        s
        for s in all_sections
        if re.search(
            r"\b(durable|operational standards?|rule|preference|delegation)\b",
            s["section"],
            re.IGNORECASE,
        )
    ]

    return {
        "theme_totals": dict(theme_totals.most_common()),
        "recurring_themes": recurring_themes,
        "all_sections": all_sections,
        "durable_sections": durable_sections,
        "stale_signals": all_stale,
        "active_files": len(memory_files),
    }


# ---------------------------------------------------------------------------
# Phase 3 — Consolidate
# ---------------------------------------------------------------------------


def consolidate(memory_files: list, signal: dict) -> dict:
    """
    Synthesize a structured consolidation report from gathered signals.
    """
    theme_totals = signal.get("theme_totals", {})
    recurring = signal.get("recurring_themes", {})
    durable_sections = signal.get("durable_sections", [])

    top_themes = sorted(theme_totals.items(), key=lambda x: x[1], reverse=True)[:5]

    active_categories = []
    category_map = {
        "operational_rules": "operational_rules (infrastructure constraints)",
        "user_preferences": "user_preferences (behavioral/personal)",
        "infrastructure": "infrastructure (config/ops facts)",
        "research_signals": "research_signals (geopolitical/news monitoring)",
        "engineering": "engineering (code/implementation work)",
        "memory_system": "memory_system (self-referential consolidation)",
        "project_milestones": "project_milestones (completed/shipped work)",
    }
    for key, label in category_map.items():
        if key in theme_totals:
            active_categories.append(label)

    synthesis_notes = []
    if not memory_files:
        synthesis_notes.append(
            "No daily memory files found in window — nothing to consolidate."
        )
    else:
        if durable_sections:
            synthesis_notes.append(
                f"{len(durable_sections)} durable/operational section(s) found — "
                "candidates for root_memory or shared_context promotion."
            )
        if recurring:
            synthesis_notes.append(
                f"{len(recurring)} theme(s) appear across multiple files: "
                + ", ".join(recurring.keys())
            )

    return {
        "top_themes": top_themes,
        "active_categories": active_categories,
        "cross_file_patterns": dict(recurring),
        "durable_section_count": len(durable_sections),
        "synthesis_notes": synthesis_notes,
    }


# ---------------------------------------------------------------------------
# Phase 4 — Prune (advisory only)
# ---------------------------------------------------------------------------


def prune(memory_files: list, signal: dict) -> dict:
    """
    Suggest stale/noisy items for potential pruning.
    Advisory only — NO destructive edits performed.
    """
    stale_signals = signal.get("stale_signals", [])

    # Group stale terms by term (lowercased)
    stale_by_term: dict = defaultdict(list)
    for s in stale_signals:
        stale_by_term[s["signal"].lower()].append(s["date"])

    # Files with high stale signal density
    stale_heavy_files = []
    for mf in memory_files:
        if len(mf.stale_signals) >= 3:
            stale_heavy_files.append(
                {
                    "file": os.path.relpath(mf.path, WORKSPACE),
                    "stale_signal_count": len(mf.stale_signals),
                }
            )

    prune_suggestions = []
    if stale_by_term:
        terms_sample = list(stale_by_term.keys())[:5]
        prune_suggestions.append(
            f"Daily files contain {len(stale_by_term)} distinct stale reference pattern(s). "
            "These may no longer be relevant: "
            + ", ".join(f'"{t}"' for t in terms_sample)
        )
    if stale_heavy_files:
        prune_suggestions.append(
            f"{len(stale_heavy_files)} daily file(s) appear stale-heavy. "
            "These are archived logs — no pruning action needed."
        )

    return {
        "stale_terms": dict(stale_by_term),
        "stale_heavy_files": stale_heavy_files,
        "prune_suggestions": prune_suggestions,
        "safety_note": (
            "No destructive edits performed. All suggestions are advisory. "
            "Daily memory files are archived logs and are not modified."
        ),
    }


# ---------------------------------------------------------------------------
# Report formatting
# ---------------------------------------------------------------------------


def format_report_markdown(report: DreamReport) -> str:
    """Render a DreamReport as structured markdown."""
    lines = [
        "# Auto-Dream Report",
        "",
        f"Generated: {report.generated_at}  ",
        f"Window: last {report.window_days} days  ",
        f"Daily files found: {report.files_found}  ",
        "",
        "---",
        "",
        "## Privacy/Safety Notes",
        "",
        "- Root `MEMORY.md` content is NOT included in this report (RULE-004, main-session only).",
        "- No files were modified. Prune suggestions are advisory only.",
        "- Daily memory files are indexed for patterns; raw content is not reproduced here.",
        "",
        "---",
        "",
        "## Phase 1 — Orient",
        "",
    ]

    orient_data = report.orient
    meta = orient_data.get("metadata", {})
    files_data = orient_data.get("files", [])

    root_meta = meta.get("root_memory_metadata", {})
    if root_meta.get("exists"):
        line_count = root_meta.get("line_count", "?")
        lines.append(f"**Root MEMORY.md:** exists ({line_count} lines)  ")
        if isinstance(line_count, int) and line_count > 180:
            lines.append(
                "> Warning: approaching 200-line limit defined in dream.md — manual review recommended."
            )
    else:
        lines.append("**Root MEMORY.md:** not found  ")
    lines += [""]

    lines += ["**Daily files indexed:**", ""]
    if files_data:
        for mf in files_data:
            err = mf.get("error", "")
            if err:
                lines.append(f"- `{mf['date']}` — ERROR: {err}")
            else:
                lines.append(
                    f"- `{mf['date']}` "
                    f"({mf['line_count']} lines, "
                    f"{len(mf['themes'])} theme categories, "
                    f"{len(mf['stale_signals'])} stale signals)"
                )
    else:
        lines.append("> No daily memory files found in window.")
    lines += [""]

    # Phase 2
    lines += ["---", "", "## Phase 2 — Gather Signal", ""]
    gather = report.gather
    theme_totals = gather.get("theme_totals", {})
    recurring = gather.get("recurring_themes", {})
    durable_secs = gather.get("durable_sections", [])

    if theme_totals:
        lines += ["**Theme signal counts (across all files):**", ""]
        for theme, count in sorted(
            theme_totals.items(), key=lambda x: x[1], reverse=True
        ):
            lines.append(f"- `{theme}`: {count} signals")
        lines += [""]

    if recurring:
        lines += ["**Recurring themes (appear in 2+ files):**", ""]
        for theme, dates in recurring.items():
            lines.append(f"- `{theme}`: {', '.join(sorted(dates))}")
        lines += [""]

    if durable_secs:
        lines += ["**Durable/operational sections found:**", ""]
        for s in durable_secs:
            lines.append(f"- [{s['date']}] `{s['section']}`")
        lines += [""]
    else:
        lines += ["> No durable sections identified.", ""]

    # Phase 3
    lines += ["---", "", "## Phase 3 — Consolidate", ""]
    cons = report.consolidate
    active_cats = cons.get("active_categories", [])
    synth_notes = cons.get("synthesis_notes", [])
    top_themes = cons.get("top_themes", [])

    if active_cats:
        lines += ["**Active knowledge categories:**", ""]
        for cat in active_cats:
            lines.append(f"- {cat}")
        lines += [""]

    if top_themes:
        lines += [
            "**Top themes by signal count:**",
            "",
            "| Theme | Signals |",
            "|---|---|",
        ]
        for theme, count in top_themes:
            lines.append(f"| `{theme}` | {count} |")
        lines += [""]

    if synth_notes:
        lines += ["**Synthesis notes:**", ""]
        for note in synth_notes:
            lines.append(f"- {note}")
        lines += [""]

    # Phase 4
    lines += [
        "---",
        "",
        "## Phase 4 — Prune (Advisory)",
        "",
        "> No destructive edits performed. All suggestions are advisory.",
        "",
    ]
    prune_data = report.prune
    prune_suggestions = prune_data.get("prune_suggestions", [])
    stale_terms = prune_data.get("stale_terms", {})

    if prune_suggestions:
        lines += ["**Prune suggestions:**", ""]
        for s in prune_suggestions:
            lines.append(f"- {s}")
        lines += [""]

    if stale_terms:
        lines += ["**Stale reference terms detected:**", ""]
        for term, dates in stale_terms.items():
            lines.append(f"- `{term}` — found in: {', '.join(sorted(dates))}")
        lines += [""]
    else:
        lines += ["> No obvious stale references found.", ""]

    lines += ["---", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main orchestration
# ---------------------------------------------------------------------------


def run_dream(days: int = 7) -> DreamReport:
    """Run the full 4-phase dream cycle. Returns a DreamReport."""
    now = datetime.now(timezone.utc).isoformat()

    # Phase 1
    memory_files, metadata = orient(days)

    # Phase 2
    signal = gather_signal(memory_files)

    # Phase 3
    consolidation = consolidate(memory_files, signal)

    # Phase 4
    prune_result = prune(memory_files, signal)

    # Serialize memory files to dicts (JSON-safe, no raw content)
    files_as_dicts = []
    for mf in memory_files:
        files_as_dicts.append(
            {
                "date": mf.date,
                "path": os.path.relpath(mf.path, WORKSPACE),
                "line_count": mf.line_count,
                "themes": mf.themes,
                "sections": mf.sections,
                "stale_signals": mf.stale_signals,
                "error": mf.error,
            }
        )

    return DreamReport(
        generated_at=now,
        window_days=days,
        files_found=len(memory_files),
        orient={"metadata": metadata, "files": files_as_dicts},
        gather=signal,
        consolidate=consolidation,
        prune=prune_result,
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the 4-phase auto-dream memory consolidation cycle."
    )
    parser.add_argument(
        "--days",
        type=int,
        default=7,
        help="Number of recent days to analyze (default: 7)",
    )
    parser.add_argument(
        "--output",
        default="",
        help=(
            "Output directory or file path. "
            "Default: memory/dream-<date>.md"
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print report to stdout without writing any files",
    )
    parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Output structured JSON instead of markdown",
    )
    args = parser.parse_args()

    report = run_dream(days=args.days)

    if args.as_json:
        output_text = json.dumps(asdict(report), indent=2, default=str)
    else:
        output_text = format_report_markdown(report)

    if args.dry_run:
        print(output_text)
        return

    # Determine output path
    today_str = date.today().isoformat()
    ext = "json" if args.as_json else "md"

    if args.output:
        out_path = args.output
        if not os.path.isabs(out_path):
            out_path = os.path.join(WORKSPACE, out_path)
        if os.path.isdir(out_path):
            out_path = os.path.join(out_path, f"dream-{today_str}.{ext}")
    else:
        out_path = os.path.join(MEMORY_DIR, f"dream-{today_str}.{ext}")

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w") as f:
        f.write(output_text)

    print(f"Dream report written to: {out_path}")
    print(f"Files analyzed: {report.files_found}")
    if report.gather.get("recurring_themes"):
        print(f"Recurring themes: {list(report.gather['recurring_themes'].keys())}")


if __name__ == "__main__":
    main()
