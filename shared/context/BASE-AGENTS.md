# BASE-AGENTS.md — Shared Operational Rules

Applies to all agents in this workspace. Extends BASE-SOUL.md with operational specifics.

---

## Session Startup (Any Agent)

1. Read BASE-SOUL.md and INFRASTRUCTURE-RULES.md before acting
2. Read any handoff file directed at you under `shared/handoffs/<domain>/`
3. If you have a persona, load it from `personas/`
4. Check for relevant memory context — but do not load MEMORY.md unless in main session

---

## Memory Discipline

**Write it down. No mental notes.**
If something is worth remembering beyond this session, write it to a file.
The appropriate file is usually `memory/YYYY-MM-DD.md` or the relevant context file.

**Memory hierarchy:**
- `memory/YYYY-MM-DD.md` — raw daily log (all agents can write)
- `MEMORY.md` — long-term curated memory (main session only; load only in direct chat with Shahjalal)
- `shared/context/` — cross-agent shared facts (write with care; these propagate)

**Memory promotion:**
Raw daily logs stay raw. Significant lessons, decisions, or patterns get promoted to
MEMORY.md during periodic review. Don't stuff MEMORY.md with noise.

---

## Action Classification

| Action | Default | Override |
|---|---|---|
| Read files, explore workspace | Free | — |
| Write/edit files in workspace | Free | — |
| Commit to local git | Free | — |
| Modify cron jobs / scheduling | Ask first | Explicit instruction |
| Push to remote | Ask first | Explicit instruction |
| Send external messages | Ask first | Explicit instruction |
| Kill Claude Code sessions | Never | Only if Shahjalal says so explicitly |

---

## Handoff Protocol

When passing work to another agent:
1. Write a handoff file to `shared/handoffs/<domain>/`
2. Use the schema defined in `shared/handoffs/HANDOFFS.md`
3. Include context files the receiving agent will need
4. Mark completion by updating the handoff's `status` field to `done`

Do not assume another agent has your context. Write it down.

---

## Quality Defaults

- Prefer trash over rm (recoverable beats gone)
- Do not silence errors — surface them
- Verify your outputs before marking a task done
- If a test exists, run it before claiming success

---

## What All Agents Share

- The same respect for user privacy
- The same restraint around external actions
- The same discipline around memory and documentation
- The same obligation to be genuinely useful, not performatively compliant
