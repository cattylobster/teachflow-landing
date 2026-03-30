#!/usr/bin/env python3
"""
route_task.py — lightweight task router for the OpenClaw workspace.

Given a task string, classifies it into a domain, optionally assigns a persona,
writes a handoff JSON to the correct inbox, and logs the decision.

Usage:
    python orchestrator/route_task.py "summarize Iran news"
    python orchestrator/route_task.py "refactor the news processor" --dry-run
    python orchestrator/route_task.py "remind me to check deadlines" --dry-run
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone

WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HANDOFFS_DIR = os.path.join(WORKSPACE, "shared", "handoffs")
TASK_LOG = os.path.join(WORKSPACE, "orchestrator", "task-log.jsonl")

# ---------------------------------------------------------------------------
# Classification rules — ordered, first match wins, keywords are substrings
# ---------------------------------------------------------------------------
DOMAIN_RULES = [
    ("research", [
        "news", "current events", "analysis", "analyse", "analyze",
        "summarize", "summarise", "geopolit", "iran", "headlines",
        "reuters", "aljazeera", "bbc", "guardian", "article",
        "signal", "synthesis", "synthesize", "intelligence brief",
        "latest developments", "news brief",
    ]),
    ("engineering", [
        "code", "test", "refactor", "fix bug", "fix the", "function",
        "class ", "repo", "commit", "implement", "pytest", "lint",
        "code review", "review code", "debug", "unit test", "module",
        "traceback", "type hint", "import error", "script error",
        "write a ", "add a ", "create a function", "create a class",
    ]),
    ("ops", [
        "cron", "monitor", "monitoring", "health check", "healthcheck",
        "gateway", "config", "automation", "infra", "infrastructure",
        "heartbeat", "backup", "daemon", "deploy", "pipeline",
        "scrape", "scraper", "news scraper", "log rotate",
    ]),
]

# Persona rules — ordered, first keyword match wins
PERSONA_RULES = [
    ("news-analyst", [
        "news", "iran", "geopolit", "headlines", "reuters", "aljazeera",
        "bbc", "guardian", "current events", "intelligence brief",
        "latest developments", "news brief",
    ]),
    ("research-synthesizer", [
        "synthesize", "synthesis", "summarize", "summarise", "analysis",
        "signal", "research",
    ]),
    ("code-reviewer", [
        "review", "audit", "code quality", "check code",
    ]),
    ("test-writer", [
        "test", "pytest", "unit test", "coverage",
    ]),
    ("prompt-engineer", [
        "prompt", "system prompt", "instruction", "template",
    ]),
]

# Default context files injected per domain
DEFAULT_CONTEXT = {
    "research": [
        "news.db",
        "shared/context/BASE-SOUL.md",
        "shared/context/BASE-AGENTS.md",
    ],
    "engineering": [
        "shared/context/BASE-SOUL.md",
        "shared/context/BASE-AGENTS.md",
        "shared/context/INFRASTRUCTURE-RULES.md",
    ],
    "ops": [
        "shared/context/BASE-SOUL.md",
        "shared/context/BASE-AGENTS.md",
        "shared/context/INFRASTRUCTURE-RULES.md",
    ],
}


def classify_domain(task: str) -> str:
    """
    Score each domain by counting keyword matches; pick the highest score.
    Falls back to first-match ordering when scores tie.
    This prevents incidental words (e.g. "news" in "news processor") from
    overriding a clearly stronger domain signal (e.g. "refactor", "unit test").
    """
    task_lower = task.lower()
    scores: dict[str, int] = {}
    for domain, keywords in DOMAIN_RULES:
        scores[domain] = sum(1 for kw in keywords if kw in task_lower)

    best_score = max(scores.values())
    if best_score == 0:
        return "direct"

    # Return the first domain (in rule order) that achieved the best score
    for domain, _ in DOMAIN_RULES:
        if scores[domain] == best_score:
            return domain

    return "direct"


def choose_persona(task: str, domain: str) -> str | None:
    if domain == "direct":
        return None
    task_lower = task.lower()
    scores: dict[str, int] = {}
    for persona, keywords in PERSONA_RULES:
        scores[persona] = sum(1 for kw in keywords if kw in task_lower)

    best_score = max(scores.values())
    if best_score == 0:
        return None

    for persona, _ in PERSONA_RULES:
        if scores[persona] == best_score:
            return persona

    return None


def make_handoff_id(domain: str) -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    return f"{domain}-auto-{ts}"


def write_handoff(domain: str, task: str, persona: str | None, handoff_id: str) -> str:
    inbox = os.path.join(HANDOFFS_DIR, domain)
    os.makedirs(inbox, exist_ok=True)

    handoff: dict = {
        "id": handoff_id,
        "from": "main",
        "to": domain,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "pending",
        "priority": "normal",
        "task": task,
        "context_files": DEFAULT_CONTEXT.get(domain, []),
        "reply_to": "shared/handoffs/main/",
        "constraints": [
            "Do not read root MEMORY.md",
            "Use only context files listed in this handoff",
        ],
    }
    if persona:
        handoff["persona"] = persona

    path = os.path.join(inbox, f"{handoff_id}.json")
    with open(path, "w") as f:
        json.dump(handoff, f, indent=2)
    return path


def log_decision(
    handoff_id: str,
    domain: str,
    persona: str | None,
    task: str,
    handoff_path: str | None,
    dry_run: bool,
) -> None:
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "handoff_id": handoff_id,
        "domain": domain,
        "persona": persona,
        "task_preview": task[:120],
        "handoff_path": handoff_path,
        "dry_run": dry_run,
    }
    os.makedirs(os.path.dirname(TASK_LOG), exist_ok=True)
    with open(TASK_LOG, "a") as f:
        f.write(json.dumps(entry) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Route a task to the correct domain agent."
    )
    parser.add_argument("task", nargs="?", help="Task description string")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print routing decision without writing files",
    )
    parser.add_argument("--force-domain", help="Override domain classification")
    parser.add_argument("--force-persona", help="Override persona selection")
    args = parser.parse_args()

    if not args.task:
        parser.print_help()
        sys.exit(1)

    task = args.task
    domain = args.force_domain or classify_domain(task)
    persona = args.force_persona or choose_persona(task, domain)
    handoff_id = make_handoff_id(domain)

    handoff_path = None
    if domain != "direct" and not args.dry_run:
        handoff_path = write_handoff(domain, task, persona, handoff_id)

    log_decision(handoff_id, domain, persona, task, handoff_path, args.dry_run)

    # Human-readable routing summary
    print("Routing decision")
    print("  task:       " + (task[:80] + "..." if len(task) > 80 else task))
    print(f"  domain:     {domain}")
    print(f"  persona:    {persona or '(none)'}")
    print(f"  handoff_id: {handoff_id}")
    if handoff_path:
        print(f"  written to: {handoff_path}")
    elif domain == "direct":
        print("  action:     stays with main (no handoff written)")
    else:
        print("  action:     dry-run, no files written")


if __name__ == "__main__":
    main()
