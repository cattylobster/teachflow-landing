#!/usr/bin/env python3
"""
delegate_claude.py — Engineering-tier Claude Code delegation helper.

Generates a structured Claude task spec from an engineering handoff JSON,
and optionally launches Claude Code non-interactively via --launch.

Usage:
    # Generate prompt artifact only (always safe, no launch):
    python orchestrator/delegate_claude.py shared/handoffs/engineering/<id>.json

    # Dry-run — show what would happen without writing or launching:
    python orchestrator/delegate_claude.py <handoff.json> --dry-run

    # Generate prompt and auto-launch Claude Code (explicit opt-in):
    python orchestrator/delegate_claude.py <handoff.json> --launch

Safety invariants:
    - Auto-launch requires explicit --launch flag; never fires automatically
    - Only accepts engineering-domain handoffs with tier=claude
    - Uses `claude --print` for non-interactive, bounded, capturable execution
    - Writes all artifacts (prompt, reply) to shared/handoffs/engineering/
    - Logs every action to orchestrator/task-log.jsonl
    - Never reads or writes root MEMORY.md
    - Does not touch cron, reminders, or ops tasks
    - Does not kill or interfere with existing Claude sessions
"""

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

WORKSPACE = Path(__file__).parent.parent
HANDOFFS_DIR = WORKSPACE / "shared" / "handoffs"
TASK_LOG = WORKSPACE / "orchestrator" / "task-log.jsonl"

# Persona → role description mapping (mirrors claude-task-template.md language)
PERSONA_ROLES = {
    "code-reviewer": "a Python engineer focused on code quality, correctness, and minimal change",
    "test-writer": "a Python engineer focused on testing, verification, and coverage",
    "prompt-engineer": "a prompt engineer focused on structured delegation and spec clarity",
    "research-synthesizer": "a software engineer focused on clean implementation",
    "news-analyst": "a software engineer focused on clean implementation",
}
DEFAULT_ROLE = "a software engineer focused on correctness and minimal change"


# ---------------------------------------------------------------------------
# Prompt generation
# ---------------------------------------------------------------------------

def generate_claude_prompt(handoff: dict) -> str:
    """
    Build a structured Claude task spec from a handoff dict.
    Follows the claude-task-template.md format used across this workspace.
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
        f"```text",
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
        "When the task is completely finished and verified, run this exact command so OpenClaw is notified immediately:",
        "",
        "```bash",
        "openclaw system event --text \"Claude finished: [brief summary]\" --mode now",
        "```",
        "",
        "Replace `[brief summary]` with a short concrete completion summary.",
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


# ---------------------------------------------------------------------------
# Artifact I/O
# ---------------------------------------------------------------------------

def write_prompt_artifact(handoff: dict, prompt: str, dry_run: bool) -> Path:
    """
    Write the generated prompt to shared/handoffs/engineering/<id>.prompt.md.
    Returns the artifact path (even in dry-run, for logging purposes).
    """
    handoff_id = handoff.get("id", "unknown")
    artifact_path = HANDOFFS_DIR / "engineering" / f"{handoff_id}.prompt.md"

    if not dry_run:
        artifact_path.parent.mkdir(parents=True, exist_ok=True)
        artifact_path.write_text(prompt, encoding="utf-8")

    return artifact_path


def write_reply_artifact(handoff: dict, output: str, returncode: int, dry_run: bool) -> Path:
    """
    Write Claude's captured output to shared/handoffs/main/<id>.reply.json.
    Returns the reply path.
    """
    handoff_id = handoff.get("id", "unknown")
    reply_id = f"{handoff_id}.reply"
    reply_dir_rel = handoff.get("reply_to", "shared/handoffs/main/")
    reply_dir = WORKSPACE / reply_dir_rel.rstrip("/")

    reply: dict = {
        "id": reply_id,
        "in_reply_to": handoff_id,
        "from": "engineering",
        "to": "main",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "done" if returncode == 0 else "error",
        "task": handoff.get("task", ""),
        "execution_tier": handoff.get("execution_tier", "claude"),
        "delegate": "claude-code",
        "returncode": returncode,
        "output_preview": output[:500] if output else "",
        "notes": ["Executed by delegate_claude.py (engineering auto-delegation)"],
    }

    reply_path = reply_dir / f"{reply_id}.json"

    if not dry_run:
        reply_dir.mkdir(parents=True, exist_ok=True)
        reply_path.write_text(json.dumps(reply, indent=2), encoding="utf-8")

    return reply_path


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

def log_delegation(
    handoff: dict,
    prompt_path: Path,
    reply_path: Path | None,
    launched: bool,
    returncode: int | None,
    dry_run: bool,
    error: str | None = None,
) -> None:
    """Append a delegation event record to task-log.jsonl."""
    entry: dict = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event": "claude_delegation",
        "handoff_id": handoff.get("id"),
        "domain": handoff.get("to", "engineering"),
        "execution_tier": handoff.get("execution_tier", "claude"),
        "persona": handoff.get("persona"),
        "prompt_artifact": str(prompt_path),
        "launched": launched,
        "dry_run": dry_run,
    }
    if reply_path is not None:
        entry["reply_path"] = str(reply_path)
    if returncode is not None:
        entry["returncode"] = returncode
    if error:
        entry["error"] = error

    TASK_LOG.parent.mkdir(parents=True, exist_ok=True)
    with TASK_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


# ---------------------------------------------------------------------------
# Guard: reject non-engineering or non-claude-tier handoffs
# ---------------------------------------------------------------------------

def validate_handoff(handoff: dict) -> str | None:
    """
    Return an error string if the handoff is not eligible for Claude delegation,
    or None if it is safe to proceed.
    """
    domain = handoff.get("to", "")
    tier = handoff.get("execution_tier", "")

    if domain != "engineering":
        return f"Handoff domain is '{domain}', not 'engineering' — delegate_claude only handles engineering tasks"

    if tier != "claude":
        return f"Handoff execution_tier is '{tier}', not 'claude' — skipping delegation"

    return None


# ---------------------------------------------------------------------------
# Launch
# ---------------------------------------------------------------------------

def launch_claude(prompt: str, handoff: dict, dry_run: bool) -> tuple[str, int]:
    """
    Run `claude --print` non-interactively with the prompt on stdin.
    Returns (stdout_output, returncode).

    In dry-run mode: prints what would be run, returns ("", 0).
    """
    cmd = ["claude", "--print"]

    if dry_run:
        print(f"[dry-run] Would run: {' '.join(cmd)}")
        print(f"[dry-run] Prompt length: {len(prompt)} chars")
        print(f"[dry-run] Handoff: {handoff.get('id')}")
        return ("", 0)

    print(f"[delegate_claude] Launching: {' '.join(cmd)}")
    print(f"[delegate_claude] Handoff: {handoff.get('id')}")

    try:
        result = subprocess.run(
            cmd,
            input=prompt,
            capture_output=True,
            text=True,
            timeout=300,  # 5-minute hard ceiling
            cwd=str(WORKSPACE),
        )
        return (result.stdout, result.returncode)

    except subprocess.TimeoutExpired:
        print("[delegate_claude] ERROR: claude --print timed out after 300s", file=sys.stderr)
        return ("", 124)  # 124 = timeout exit code (GNU convention)

    except FileNotFoundError:
        print("[delegate_claude] ERROR: 'claude' not found in PATH", file=sys.stderr)
        return ("", 127)  # 127 = command not found


# ---------------------------------------------------------------------------
# Main delegation entry point (importable)
# ---------------------------------------------------------------------------

def delegate(handoff: dict, launch: bool = False, dry_run: bool = False) -> dict:
    """
    Core delegation function — importable by route_task.py or other callers.

    Args:
        handoff:  Engineering handoff dict (must have to=engineering, tier=claude)
        launch:   If True, auto-launch `claude --print` (opt-in only)
        dry_run:  If True, print actions without writing files or launching

    Returns:
        Result dict with keys: prompt_artifact, reply_path (if launched),
        launched, returncode (if launched), error (if any).
    """
    result: dict = {"handoff_id": handoff.get("id"), "launched": False}

    # Guard: only engineering/claude tasks
    guard_error = validate_handoff(handoff)
    if guard_error:
        result["error"] = guard_error
        print(f"[delegate_claude] SKIPPED: {guard_error}", file=sys.stderr)
        return result

    # Always generate the prompt artifact
    prompt = generate_claude_prompt(handoff)
    prompt_path = write_prompt_artifact(handoff, prompt, dry_run)
    result["prompt_artifact"] = str(prompt_path)

    if dry_run:
        print(f"[dry-run] Prompt artifact: {prompt_path}")
    else:
        print(f"[delegate_claude] Prompt artifact: {prompt_path}")

    reply_path = None
    returncode = None

    if launch:
        output, returncode = launch_claude(prompt, handoff, dry_run)
        result["launched"] = True
        result["returncode"] = returncode

        if not dry_run:
            reply_path = write_reply_artifact(handoff, output, returncode, dry_run)
            result["reply_path"] = str(reply_path)
            status = "done" if returncode == 0 else f"error (rc={returncode})"
            print(f"[delegate_claude] Reply written: {reply_path} [{status}]")
        else:
            # Compute where the reply would go
            reply_path = write_reply_artifact(handoff, "", 0, dry_run=True)
            result["reply_path"] = str(reply_path)
            print(f"[dry-run] Would write reply: {reply_path}")

    log_delegation(
        handoff=handoff,
        prompt_path=prompt_path,
        reply_path=reply_path,
        launched=launch,
        returncode=returncode,
        dry_run=dry_run,
    )

    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Generate a Claude task spec from an engineering handoff JSON "
            "and optionally auto-launch Claude Code."
        )
    )
    parser.add_argument(
        "handoff_path",
        help="Path to an engineering handoff JSON file",
    )
    parser.add_argument(
        "--launch",
        action="store_true",
        help="Auto-launch `claude --print` with the generated prompt (opt-in)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would happen without writing files or launching Claude",
    )
    args = parser.parse_args()

    # Load handoff
    handoff_path = Path(args.handoff_path)
    if not handoff_path.is_absolute():
        handoff_path = Path.cwd() / handoff_path

    if not handoff_path.exists():
        print(f"ERROR: handoff file not found: {handoff_path}", file=sys.stderr)
        sys.exit(1)

    with handoff_path.open(encoding="utf-8") as f:
        handoff = json.load(f)

    result = delegate(handoff, launch=args.launch, dry_run=args.dry_run)

    print()
    print("Delegation result")
    print(f"  handoff_id:      {result.get('handoff_id')}")
    print(f"  prompt_artifact: {result.get('prompt_artifact', '(not written)')}")
    print(f"  launched:        {result.get('launched', False)}")
    if result.get("returncode") is not None:
        print(f"  returncode:      {result['returncode']}")
    if result.get("reply_path"):
        print(f"  reply_path:      {result['reply_path']}")
    if result.get("error"):
        print(f"  error:           {result['error']}")
        sys.exit(1)


if __name__ == "__main__":
    main()
