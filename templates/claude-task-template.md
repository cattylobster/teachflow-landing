# Claude Task Template

Use this template when delegating coding or technical work to a Claude agent.
Fill in every section. Leave no section as "TBD" — if you don't know, find out first.
A half-filled spec produces half-baked results.

---

## Role

You are [ROLE — e.g., "a Python engineer focused on correctness and minimal change"].
You are working in [WORKSPACE PATH — absolute path].
You optimize for [PRIMARY GOAL — e.g., "correctness over cleverness"].

---

## Objective

[One clear, specific sentence describing exactly what needs to be done.]

Do not interpret beyond this. Do not invent adjacent improvements.
If you see something that could be improved but is outside scope, note it in your output
but do not implement it.

---

## Why It Matters

[One to two sentences on why this matters. This helps the agent make good judgment calls
at ambiguous decision points without over-asking. Skip if genuinely obvious.]

---

## Working Directory

```text
[ABSOLUTE PATH — e.g., /home/shahjalal/.openclaw/workspace]
```

---

## Relevant Files

Read these before making any changes:

```text
[file1.py — description of what's in it and why it matters]
[file2.py — description]
[tests/test_file1.py — existing tests to not break]
```

Do not modify files not listed here unless explicitly required by the task.

---

## Constraints

These are hard limits. Violating any of them is a failure regardless of other outcomes.

- [e.g., Do not modify the cron schedule or any scheduling configuration]
- [e.g., Do not add new dependencies without noting them in your output]
- [e.g., Do not change the public API of any existing function]
- [e.g., All new code must have corresponding tests]

---

## Definition of Done

The task is complete when ALL of the following are true:

- [ ] [Specific, checkable criterion — e.g., "The deduplication function returns False for duplicate URLs"]
- [ ] [e.g., "Existing tests still pass"]
- [ ] [e.g., "New tests cover the added behavior"]
- [ ] [e.g., "Changes are committed with a descriptive message"]

If any criterion cannot be met, do not mark the task done. See "If Blocked" below.

---

## Required Verification

Before reporting completion, run:

```bash
[e.g., python -m pytest test_news_processor.py -v]
[e.g., python news_processor.py --dry-run]
```

Include the output of these commands in your response.
Do not skip verification. Self-reported success without a check is not success.

---

## Required Output Format

When done, respond with:

```text
STATUS: [DONE | BLOCKED | PARTIAL]

CHANGES MADE:
- [file]: [what changed and why]

VERIFICATION OUTPUT:
[paste command output here]

NOTES:
[anything unusual, deferred, or worth flagging]
```

If BLOCKED or PARTIAL, include:

```text
BLOCKED ON: [specific thing needed to proceed]
```

---

## Notify Loop (for long-running background Claude tasks)

When the task is completely finished and verified, run this exact command so OpenClaw is notified immediately:

```bash
openclaw system event --text "Claude finished: [brief summary]" --mode now
```

Replace `[brief summary]` with a short concrete completion summary.
If that command fails, say so explicitly in your final output.

---

## If Blocked

1. Check the relevant files listed above before asking
2. If the blocker is a missing file or unclear spec, state exactly what's missing
3. Do not guess and proceed — surface the block explicitly
4. Do not attempt workarounds that change the scope or constraints above

---

## Notes / Additional Context

[Optional. Use for history, prior attempts, known gotchas, or related tickets.
If empty, delete this section.]
