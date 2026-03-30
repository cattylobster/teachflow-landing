#!/usr/bin/env python3
"""
build_prompt.py — Orchestrator-owned prompt/spec generation for Claude delegations.

Prompt generation belongs to the orchestrator, not the execution layer.
This module builds task-specific, persona-shaped prompts for Claude Code sessions.

delegate_claude.py consumes these prompts as execution input — it does not generate them.
route_task.py (or any orchestrator caller) calls generate_claude_prompt() before
handing off to delegate_claude.delegate(prompt=...).

Usage:
    from build_prompt import generate_claude_prompt
    prompt = generate_claude_prompt(handoff)
    result = delegate(handoff, prompt=prompt, launch=True)
"""

from pathlib import Path

WORKSPACE = Path(__file__).parent.parent

# Persona → role description (task-specific framing, not generic)
PERSONA_ROLES = {
    "code-reviewer": "a Python engineer focused on code quality, correctness, and minimal change",
    "test-writer": "a Python engineer focused on testing, verification, and coverage",
    "prompt-engineer": "a prompt engineer focused on structured delegation and spec clarity",
    "research-synthesizer": "a software engineer focused on clean implementation",
    "news-analyst": "a software engineer focused on clean implementation",
}
DEFAULT_ROLE = "a software engineer focused on correctness and minimal change"


def generate_claude_prompt(handoff: dict) -> str:
    """
    Build a structured, persona-shaped Claude task spec from a handoff dict.

    This is the authoritative prompt builder for Claude Code delegation.
    Called by the orchestrator (route_task.py or equivalent) before handing
    off to delegate_claude.py for execution — never called by delegate_claude itself.

    The generated prompt includes:
      - persona-specific role framing
      - exact task description (no interpretation added)
      - context file list
      - hard constraints
      - definition of done with test verification step
      - mandatory openclaw notify hook command
      - required output format

    Args:
        handoff: Engineering handoff dict. Expected keys:
            id, task, persona, context_files, constraints, created_at,
            execution_tier, reply_to.

    Returns:
        Formatted prompt string ready to pipe to `claude --print`.
    """
    task = handoff.get("task", "(no task description)")
    handoff_id = handoff.get("id", "unknown")
    persona = handoff.get("persona")
    context_files = handoff.get("context_files", [])
    constraints = handoff.get("constraints", [])

    role = PERSONA_ROLES.get(persona, DEFAULT_ROLE)

    lines = [
        f"# Claude Task: {handoff_id}",
        "",
        "## Role",
        "",
        f"You are {role}.",
        f"You are working in {WORKSPACE}.",
        "You optimize for correctness over cleverness. Do not invent adjacent improvements.",
        "",
        "## Objective",
        "",
        task,
        "",
        "Do not interpret beyond this. If you see something improvable but out of scope,",
        "note it in your output but do not implement it.",
        "",
        "## Why It Matters",
        "",
        "This task was classified as engineering-tier by the OpenClaw orchestrator",
        "and delegated to Claude Code for implementation.",
        "",
        "## Working Directory",
        "",
        "```text",
        str(WORKSPACE),
        "```",
        "",
    ]

    if context_files:
        lines += [
            "## Relevant Files",
            "",
            "Read these before making any changes:",
            "",
            "```text",
        ]
        for cf in context_files:
            lines.append(cf)
        lines += ["```", ""]
        lines.append("Do not modify files not listed here unless explicitly required by the task.")
        lines.append("")

    hard_constraints = list(constraints) or [
        "Do not read root MEMORY.md",
        "Use only context files listed in this handoff",
    ]
    hard_constraints += [
        "Do not touch cron schedules or reminder logic",
        "Do not add new dependencies without noting them in your output",
    ]

    lines += [
        "## Constraints",
        "",
        "These are hard limits. Violating any of them is a failure regardless of other outcomes.",
        "",
    ]
    for c in hard_constraints:
        lines.append(f"- {c}")
    lines.append("")

    lines += [
        "## Definition of Done",
        "",
        "The task is complete when ALL of the following are true:",
        "",
        "- [ ] Task completed as described in Objective",
        "- [ ] All existing tests still pass",
        "- [ ] New tests cover any new behavior",
        "- [ ] Changes are committed with a descriptive message",
        "",
        "## Required Verification",
        "",
        "Before reporting completion, run:",
        "",
        "```bash",
        "python -m pytest orchestrator/test_orchestrator.py -v",
        "```",
        "",
        "Include the output in your response. Do not skip verification.",
        "",
        "## Notify Loop (mandatory for delegated/background Claude tasks)",
        "",
        "When the task is completely finished and verified, run this exact command so Shahjalal receives a real assistant update immediately:",
        "",
        "```bash",
        'openclaw agent --agent main --message "Claude finished: [brief summary]" --deliver',
        "```",
        "",
        "Replace `[brief summary]` with a short concrete completion summary.",
        "This runs an agent turn and delivers the response to the user's channel (Telegram).",
        "If that command fails, say so explicitly in your final output.",
        "This notify step is part of the task contract, not optional.",
        "",
        "## Required Output Format",
        "",
        "When done, respond with:",
        "",
        "```text",
        "STATUS: [DONE | BLOCKED | PARTIAL]",
        "",
        "CHANGES MADE:",
        "- [file]: [what changed and why]",
        "",
        "VERIFICATION OUTPUT:",
        "[paste command output here]",
        "",
        "NOTES:",
        "[anything unusual, deferred, or worth flagging]",
        "```",
        "",
        "## If Blocked",
        "",
        "1. Check the relevant files listed above before asking",
        "2. If the blocker is a missing file or unclear spec, state exactly what is missing",
        "3. Do not guess and proceed — surface the block explicitly",
        "",
        "## Notes / Additional Context",
        "",
        f"Handoff ID: {handoff_id}",
        f"Routed at: {handoff.get('created_at', 'unknown')}",
        f"Execution tier: {handoff.get('execution_tier', 'claude')}",
        f"Persona: {persona or '(none)'}",
    ]

    return "\n".join(lines) + "\n"
