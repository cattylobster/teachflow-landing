#!/usr/bin/env python3
"""
route_task.py — orchestrator task router with model-tiered delegation.

The main assistant acts as the real orchestrator: it makes the routing decision
first, then heuristics provide supporting signal. The result encodes:
  - domain: research | engineering | ops | direct
  - execution_tier: main | featherless | claude | route-only
  - persona: optional one-shot persona to activate
  - auto_execute_safe: whether run_handoff.py may auto-execute this
  - rationale: why the decision was made

Model-tiering policy:
  main        — judgment, synthesis, personal, memory-heavy, ambiguous, or
                final-integration tasks. Always safe; always the default.
  featherless — bounded, low-context, low-risk subtasks: classification,
                extraction, reformatting, structured summaries, scoring.
                No personal data. Spec/artifact is generated; execution is
                route-only for now (Featherless endpoint not tested live).
  claude      — real coding, implementation, test-writing, refactor, review.
                Any task requiring file changes or serious technical work.
  route-only  — ops tasks touching automation/cron/infra. Written to inbox
                for human or future agent review; never auto-executed.

Usage:
    python orchestrator/route_task.py "summarize Iran news"
    python orchestrator/route_task.py "extract topic tags from headlines" --dry-run
    python orchestrator/route_task.py "refactor the news processor" --dry-run
    python orchestrator/route_task.py "remind me to check deadlines" --dry-run
    python orchestrator/route_task.py "fix bug in route_task" --delegate
    python orchestrator/route_task.py "refactor module" --delegate --launch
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
# Domain classification rules
# Scored: each domain gets one point per matching keyword. Highest score wins.
# Falls back to first-match on tie. Falls back to "direct" on zero score.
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

# ---------------------------------------------------------------------------
# Persona rules — scored, first winner assigned
# ---------------------------------------------------------------------------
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

# ---------------------------------------------------------------------------
# Model-tiering: indicators that shift a research task toward Featherless
# or keep it with main (judgment/synthesis required).
# ---------------------------------------------------------------------------

# Featherless-eligible signals: bounded, structured, low-context subtasks
FEATHERLESS_INDICATORS = [
    "classify", "categorize", "extract", "reformat", "structure",
    "list the", "enumerate", "tag", "label", "score",
    "format", "convert", "parse", "identify topics",
]

# Main-only signals: judgment, synthesis, personal, ambiguous
MAIN_INDICATORS = [
    "what does this mean", "synthesize", "synthesis", "decide",
    "should i", "what should", "what do you think", "plan",
    "personal", "my schedule", "remind me", "memory", "assess",
]


# ---------------------------------------------------------------------------
# Classification helpers
# ---------------------------------------------------------------------------

def classify_domain(task: str) -> str:
    """
    Score each domain by counting keyword matches; pick the highest score.
    Falls back to first-match ordering when scores tie.
    """
    task_lower = task.lower()
    scores: dict[str, int] = {}
    for domain, keywords in DOMAIN_RULES:
        scores[domain] = sum(1 for kw in keywords if kw in task_lower)

    best_score = max(scores.values())
    if best_score == 0:
        return "direct"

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


def determine_execution_tier(task: str, domain: str) -> tuple[str, str]:
    """
    Returns (tier, rationale).

    tier values:
      main        — orchestrator handles directly
      featherless — eligible for Featherless delegation (bounded subtask)
      claude      — requires Claude Code (coding / file changes)
      route-only  — handoff written; no auto-execution
    """
    task_lower = task.lower()

    if domain == "direct":
        return (
            "main",
            "personal/ambiguous task — stays with orchestrator, no delegation",
        )

    if domain == "engineering":
        return (
            "claude",
            "coding/implementation task — requires Claude Code with full file access",
        )

    if domain == "ops":
        return (
            "route-only",
            "ops task touches automation/cron/infra — human review required before execution",
        )

    if domain == "research":
        main_hits = [kw for kw in MAIN_INDICATORS if kw in task_lower]
        if main_hits:
            return (
                "main",
                f"synthesis/judgment signals detected ({', '.join(main_hits[:3])}) — orchestrator handles",
            )

        fl_hits = [kw for kw in FEATHERLESS_INDICATORS if kw in task_lower]
        if fl_hits:
            return (
                "featherless",
                f"bounded structured subtask ({', '.join(fl_hits[:3])}) — Featherless-eligible (route/spec-only until endpoint tested)",
            )

        return (
            "main",
            "research task without strong featherless signals — executed directly by orchestrator",
        )

    return ("main", f"unknown domain '{domain}' — defaults to main")


def is_auto_execute_safe(domain: str, tier: str) -> bool:
    """
    True only when run_handoff.py can safely auto-execute this without
    human review. Currently: research tasks assigned to main or featherless.
    """
    return domain == "research" and tier in ("main", "featherless")


# ---------------------------------------------------------------------------
# Handoff I/O
# ---------------------------------------------------------------------------

def make_handoff_id(domain: str) -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    return f"{domain}-auto-{ts}"


def write_handoff(
    domain: str,
    task: str,
    persona: str | None,
    handoff_id: str,
    tier: str,
    rationale: str,
    auto_execute_safe: bool,
) -> str:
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
        "execution_tier": tier,
        "auto_execute_safe": auto_execute_safe,
        "routing_rationale": rationale,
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
    tier: str,
    persona: str | None,
    task: str,
    rationale: str,
    auto_execute_safe: bool,
    handoff_path: str | None,
    dry_run: bool,
) -> None:
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "handoff_id": handoff_id,
        "domain": domain,
        "execution_tier": tier,
        "persona": persona,
        "auto_execute_safe": auto_execute_safe,
        "rationale": rationale,
        "task_preview": task[:120],
        "handoff_path": handoff_path,
        "dry_run": dry_run,
    }
    os.makedirs(os.path.dirname(TASK_LOG), exist_ok=True)
    with open(TASK_LOG, "a") as f:
        f.write(json.dumps(entry) + "\n")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Route a task to the correct domain + execution tier."
    )
    parser.add_argument("task", nargs="?", help="Task description string")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print routing decision without writing files",
    )
    parser.add_argument("--force-domain", help="Override domain classification")
    parser.add_argument("--force-persona", help="Override persona selection")
    parser.add_argument("--force-tier", help="Override execution tier")
    parser.add_argument(
        "--delegate",
        action="store_true",
        help="For engineering-tier tasks: generate Claude delegation prompt artifact",
    )
    parser.add_argument(
        "--launch",
        action="store_true",
        help="With --delegate: also auto-launch `claude --print` (opt-in)",
    )
    args = parser.parse_args()

    if not args.task:
        parser.print_help()
        sys.exit(1)

    task = args.task
    domain = args.force_domain or classify_domain(task)
    persona = args.force_persona or choose_persona(task, domain)
    tier, rationale = determine_execution_tier(task, domain)
    if args.force_tier:
        tier = args.force_tier
        rationale = f"manually overridden to {tier}"
    auto_safe = is_auto_execute_safe(domain, tier)
    handoff_id = make_handoff_id(domain)

    handoff_path = None
    handoff_data = None
    if domain != "direct" and not args.dry_run:
        handoff_path = write_handoff(
            domain, task, persona, handoff_id, tier, rationale, auto_safe
        )
        # Re-load to pass the full dict to delegate_claude if needed
        import json as _json
        with open(handoff_path) as _f:
            handoff_data = _json.load(_f)

    log_decision(
        handoff_id, domain, tier, persona, task, rationale,
        auto_safe, handoff_path, args.dry_run,
    )

    # Human-readable routing summary
    print("Routing decision")
    print("  task:          " + (task[:76] + "..." if len(task) > 76 else task))
    print(f"  domain:        {domain}")
    print(f"  execution_tier:{tier}")
    print(f"  persona:       {persona or '(none)'}")
    print(f"  auto_execute:  {auto_safe}")
    print(f"  rationale:     {rationale}")
    print(f"  handoff_id:    {handoff_id}")
    if handoff_path:
        print(f"  written to:    {handoff_path}")
    elif domain == "direct":
        print("  action:        stays with main (no handoff written)")
    else:
        print("  action:        dry-run, no files written")

    # Engineering delegation (opt-in via --delegate)
    if args.delegate and domain == "engineering" and tier == "claude":
        from delegate_claude import delegate as _delegate  # local import; keeps module optional
        from build_prompt import generate_claude_prompt as _gen_prompt  # orchestrator owns prompt generation

        if args.dry_run:
            # Build a minimal handoff dict for dry-run (no file was written)
            _dry_handoff = {
                "id": handoff_id,
                "from": "main",
                "to": domain,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "status": "pending",
                "task": task,
                "execution_tier": tier,
                "persona": persona,
                "context_files": DEFAULT_CONTEXT.get(domain, []),
                "reply_to": "shared/handoffs/main/",
                "constraints": [
                    "Do not read root MEMORY.md",
                    "Use only context files listed in this handoff",
                ],
            }
            _prompt = _gen_prompt(_dry_handoff)
            delegation_result = _delegate(_dry_handoff, launch=args.launch, dry_run=True, prompt=_prompt)
        else:
            _prompt = _gen_prompt(handoff_data)
            delegation_result = _delegate(handoff_data, launch=args.launch, dry_run=False, prompt=_prompt)

        print()
        print("Delegation")
        print(f"  prompt_artifact: {delegation_result.get('prompt_artifact', '(not written)')}")
        if delegation_result.get("launched"):
            print(f"  launched:        True")
            print(f"  returncode:      {delegation_result.get('returncode')}")
        if delegation_result.get("reply_path"):
            print(f"  reply_path:      {delegation_result.get('reply_path')}")
        if delegation_result.get("error"):
            print(f"  delegation_error:{delegation_result.get('error')}")
    elif args.delegate and (domain != "engineering" or tier != "claude"):
        print(f"  --delegate:      skipped (domain={domain}, tier={tier}; only for engineering/claude)")


if __name__ == "__main__":
    main()
