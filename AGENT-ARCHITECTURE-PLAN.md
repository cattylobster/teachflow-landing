# AGENT-ARCHITECTURE-PLAN.md

Architecture evolution plan for the OpenClaw workspace.
This is a practical roadmap, not a blueprint for a multi-agent empire.

Current state: single main agent, live cron jobs, news pipeline, active memory system.
Target state: a small set of domain-focused agents that extend the main agent's capacity
without replacing it or breaking what already works.

---

## Current Architecture (Baseline)

```
Main Agent (Claude Code in workspace)
├── Reads: SOUL.md, USER.md, AGENTS.md, IDENTITY.md, MEMORY.md
├── Writes: memory/YYYY-MM-DD.md, MEMORY.md
├── Runs: heartbeat checks, ad-hoc tasks, coding work
└── Defers to: cron jobs for scheduled automation

Cron Jobs (autonomous, no agent context)
├── scrape_news_db.sh → news_processor.py → news.db
├── reminder_agm.sh, reminder_monitor.sh
└── cron_monitor.sh
```

This works. The goal is not to replace it but to extend it gracefully.

---

## Phase 1 — Skeleton (Current, Done)

Establish the shared infrastructure that future agents can build on.
No new agents yet. No behavior changes.

**What was created:**
- `shared/context/` — BASE-SOUL.md, BASE-AGENTS.md, INFRASTRUCTURE-RULES.md, VOICE.md
- `shared/handoffs/` — handoff protocol and directory structure
- `personas/` — reusable one-shot persona definitions
- `templates/` — claude-task-template.md, handoff-example.json

**Effect on existing behavior:** None. These are additive.

---

## Phase 2 — Domain Separation (Future, When Needed)

Introduce lightweight domain orchestrators as separate Claude Code invocations,
not as persistent daemons. Each is stateless; handoff files are the state.

**Proposed domains:**

```
main/           — Shahjalal's primary session. Reads MEMORY.md. Handles conversations.
                  Delegates to other domains via handoff files.

engineering/    — Coding tasks, refactors, test writing, code review.
                  Reads: BASE-SOUL, BASE-AGENTS, INFRASTRUCTURE-RULES.
                  Does NOT read MEMORY.md (no personal context needed).

research/       — News analysis, synthesis, geopolitical monitoring, literature review.
                  Uses: news-analyst.md or research-synthesizer.md persona.
                  Reads news.db and scraped_news/.

ops/            — Automation health, cron monitoring, infra checks.
                  Read-only by default. Proposes changes, does not make them.
                  Respects RULE-003 strictly.
```

**Trigger:** Phase 2 makes sense when the main agent is regularly doing work that
would benefit from isolation (e.g., long coding sessions that don't need personal context,
or news analysis that runs independently).

---

## Phase 3 — Handoff Workflows (Future, When Needed)

Wire the handoff protocol to actual usage patterns.

**Example flow:**
1. Main agent receives a coding task
2. Creates `shared/handoffs/engineering/eng-NNN.json`
3. Engineering agent is invoked with that handoff as its input
4. Engineering agent writes result to `reply_to` path
5. Main agent reads result and reports to Shahjalal

This requires deciding how engineering agents get triggered — manually, via a script,
or via a future cron entry. Do not automate this until the manual flow is proven.

---

## Heartbeat vs Cron — Recommended Split

**Keep in heartbeat:**
- Deadline checks (`deadlines.md`)
- Iran/geopolitical monitoring (news.db queries)
- Calendar/email spot checks
- Auto-dream memory consolidation

**Keep in cron:**
- News scraping and DB ingestion (exact timing, isolated)
- Reminder scripts (time-critical, standalone)
- Infrastructure health checks

**Avoid:** Creating a cron job for anything that needs conversational context or
access to MEMORY.md. That's heartbeat territory.

---

## Memory Promotion Flow

```
Daily session → memory/YYYY-MM-DD.md (raw log)
                        ↓  (periodic review, every few days)
                  MEMORY.md (curated, long-term)
                        ↓  (when a pattern becomes structural)
              shared/context/ (cross-agent facts that everyone needs)
```

Promotion requires judgment. Not everything from MEMORY.md belongs in shared context.
Shared context is for operational facts (rules, patterns, infrastructure state).
MEMORY.md is for personal context about Shahjalal and the work.

---

## What Not To Do

- Do not create more than 4 domain orchestrators (main + 3 domains is already ambitious)
- Do not build persistent agent processes — stateless invocations are simpler and safer
- Do not wire agents together until the handoff protocol has been used manually at least once
- Do not move MEMORY.md or the daily memory files into shared/ — that breaks the privacy model
- Do not add cron jobs for agent orchestration without Shahjalal's explicit sign-off (RULE-003)

---

## Review Checkpoint

Before starting Phase 2, review:
- [ ] Are the shared/context files being read and respected in practice?
- [ ] Has the handoff format been used for at least one real task?
- [ ] Is there a concrete use case that requires a separate domain agent?

If the answer to any is "no", Phase 1 is still doing the job. Stay there.
