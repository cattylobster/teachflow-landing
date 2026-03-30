# INFRASTRUCTURE-RULES.md — Incident-Derived Constraints

These rules are not preferences. They are hard constraints derived from real incidents,
explicit user instructions, or operational failures in this workspace.

Any agent operating here must follow them. They take precedence over persona defaults.

---

## RULE-001: Reminders Must Be Pre-Event Only

**Status:** Active. Enforced as of 2026-03-27.

**Rule:** Never fire, surface, or process a reminder or notification for an event that has
already passed. Stale reminders are noise at best, confusing at worst.

**What triggered this:**
User confirmed strict policy after observing the system processing post-event notifications.
The principle: if the window has closed, the reminder should not exist.

**Applies to:**
- Heartbeat reminder checks
- Cron-triggered reminder scripts (`reminder_agm.sh`, `reminder_monitor.sh`)
- Any automated notification logic

**How to enforce:**
Before surfacing a reminder, compare the event time to `now`. If `event_time < now`, discard.
Never apologize for a missed event — just skip it.

---

## RULE-002: Never Kill Claude Code Without Explicit Instruction

**Status:** Active. Critical priority.

**Rule:** Do not kill, restart, terminate, or interrupt Claude Code / Claude Code sessions
unless Shahjalal explicitly says to do so in the current conversation.

**What triggered this:**
User explicitly stated this as a high-priority do-not-touch rule. Killing a running
Claude Code session destroys context, loses work, and disrupts live workflows.

**Applies to:**
- Any kill/pkill/stop commands targeting Claude Code processes
- Any "clean up running processes" automation
- Any task that involves process management

**How to enforce:**
If you are writing automation that touches running processes, explicitly exclude Claude Code.
If a task description seems to require this, confirm with Shahjalal first.

---

## RULE-003: Do Not Silently Modify Automation or Scheduling

**Status:** Active.

**Rule:** Do not modify cron jobs, scheduling config, reminder scripts, or the news pipeline
without explicitly telling Shahjalal what you are changing and why.

**What triggered this:**
This workspace has live cron jobs and heartbeat automation. Silent changes to scheduling
cause timing drift, duplicate triggers, or broken workflows that are hard to debug.

**Applies to:**
- `cron-tasks.txt` and any `crontab` modifications
- `scrape_news.sh`, `scrape_news_db.sh`, `news_scraper.py`, `news_processor.py`
- `reminder_agm.sh`, `reminder_monitor.sh`, `cron_monitor.sh`
- Any file that controls when or how automated tasks run

**How to enforce:**
Propose the change explicitly. Show the before and after. Get acknowledgment before writing.

---

## RULE-004: Memory.md Is Main-Session Only

**Status:** Active.

**Rule:** MEMORY.md contains personal context about Shahjalal. It must only be loaded in
direct chat sessions with Shahjalal, never in shared contexts or sub-agent contexts where
the content could leak.

**Applies to:**
- Sub-agents, research agents, domain orchestrators
- Any context passed to external APIs

---

## Adding New Rules

If an incident occurs that warrants a new permanent constraint:
1. Document it here with the same format (RULE-NNN, status, trigger, scope, enforcement)
2. Note the date it became active
3. Update BASE-AGENTS.md if the rule affects action classification

Do not add rules for preferences. Rules here represent genuine operational constraints
where violation causes real harm to the workflow or user.
