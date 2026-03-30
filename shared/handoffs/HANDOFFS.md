# HANDOFFS.md — Agent Handoff Protocol

Handoffs are how agents pass work between each other in this workspace.
They are files, not in-memory state. They survive crashes. They are inspectable.

---

## Directory Structure

```
shared/handoffs/
  main/          ← tasks/results for the main orchestrator
  research/      ← tasks/results for the research domain
  engineering/   ← tasks/results for the engineering domain
  ops/           ← tasks/results for ops (cron, monitoring, infra)
  HANDOFFS.md    ← this file
```

Files inside each subdirectory are individual handoff JSON files, named by ID:
`<id>.json` — e.g., `shared/handoffs/engineering/eng-001.json`

---

## Handoff JSON Schema

```json
{
  "id": "eng-001",
  "from": "main",
  "to": "engineering",
  "created_at": "2026-03-30T14:00:00Z",
  "status": "pending",
  "priority": "normal",
  "task": "One-paragraph description of what needs to be done.",
  "context_files": [
    "news_processor.py",
    "test_news_processor.py"
  ],
  "constraints": [
    "Do not modify the cron schedule.",
    "All changes must pass existing tests."
  ],
  "definition_of_done": "Tests pass. Change committed. Output reported back.",
  "reply_to": "shared/handoffs/main/main-response-001.json",
  "notes": "Optional free-text for nuance, history, or open questions."
}
```

### Field Reference

| Field | Required | Description |
|---|---|---|
| `id` | Yes | Unique identifier, domain-prefixed, sequential |
| `from` | Yes | Originating agent/domain |
| `to` | Yes | Target agent/domain |
| `created_at` | Yes | ISO 8601 timestamp |
| `status` | Yes | `pending`, `in-progress`, `done`, `blocked`, `cancelled` |
| `priority` | Yes | `low`, `normal`, `high`, `urgent` |
| `task` | Yes | Clear, self-contained task description |
| `context_files` | No | Workspace-relative paths to relevant files |
| `constraints` | No | Hard constraints the receiving agent must respect |
| `definition_of_done` | Yes | Explicit completion criteria — no ambiguity |
| `reply_to` | No | Path where the receiving agent should write its response |
| `notes` | No | Freeform context, history, or caveats |

---

## Completion

When a task is done, the receiving agent:
1. Updates `status` to `done`
2. Adds a `completed_at` timestamp
3. Adds a `result` field with a brief summary of what was done
4. If `reply_to` is set, writes a response handoff there

Example completion:
```json
{
  "status": "done",
  "completed_at": "2026-03-30T15:30:00Z",
  "result": "Added deduplication logic to news_processor.py. 4 tests added, all pass."
}
```

---

## Blocking

If blocked, update status to `blocked` and add a `blocked_reason` field:
```json
{
  "status": "blocked",
  "blocked_reason": "Need DB schema for news.db — not documented anywhere accessible."
}
```

The originating agent or main orchestrator is responsible for resolving blocks.

---

## Crash Recovery

Because handoffs are files, they survive agent crashes.

On startup, an agent should:
1. Check its inbox directory for any `pending` or `in-progress` handoffs
2. Resume `in-progress` tasks (they were interrupted, not completed)
3. Process `pending` tasks in priority order

Do not delete completed handoff files. Archive them by appending `-done` to the filename
or moving to a `done/` subdirectory if volume becomes a problem.

---

## Inspectability

The entire handoff history should be human-readable at any time.
`ls shared/handoffs/engineering/` should give a clear picture of the work queue.
Timestamps, statuses, and IDs are mandatory for this reason.

Never use handoffs for secrets or personal data. They are operational logs.
