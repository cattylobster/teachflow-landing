# Model Tiering Policy

The orchestrator delegates work across three execution tiers.
The main assistant makes the routing decision first; heuristics provide supporting signal.

---

## Tiers

### main (orchestrator)
The default. The main assistant handles tasks directly.

**Use when:**
- Judgment, synthesis, or "what does this mean?" questions
- Personal data, memory-sensitive, or schedule-related tasks
- Ambiguous tasks with no strong domain signal
- Final integration or cross-domain reasoning
- Anything that fails to match a more specific tier

**Examples:**
- "Summarize the Iran headlines and tell me what I should watch for"
- "What should I prioritize today?"
- "Synthesize the recent geopolitical signals"

---

### featherless (bounded delegation — route/spec-only for now)
Low-context, bounded, structured subtasks with no personal data.

**Use when:**
- Classification, extraction, reformatting, tagging, scoring
- Structured intermediate outputs (lists, tables, JSON schemas)
- Short summarization with no synthesis or judgment required
- Low-risk, fully-specified tasks where the output format is clear

**Examples:**
- "Extract topic tags from these 10 headlines"
- "Classify these articles into categories"
- "Reformat this JSON into a flat CSV row"

**Execution status:**
Route/spec-only. The routing decision is made and logged, and the handoff JSON
encodes `execution_tier: featherless`. A live Featherless API endpoint has not
been tested in this environment. Direct execution is not performed until that
integration is validated.

---

### claude (Claude Code)
Real coding, implementation, test-writing, refactoring, or review tasks.
Any work involving file changes or serious technical reasoning.

**Use when:**
- Writing or modifying Python/shell/config files
- Implementing features, fixing bugs, writing tests
- Code review, refactoring, linting
- Any task where `git diff` would show real changes

**Examples:**
- "Refactor the news processor to add deduplication"
- "Write unit tests for route_task.py"
- "Fix the import error in run_handoff.py"

**Execution status:**
Route-only in the automated path. Handoff JSON is written to
`shared/handoffs/engineering/`. A human or future agent delegates
to a Claude Code session using `templates/claude-task-template.md`.

---

### route-only (ops)
Ops tasks that touch automation, cron, infrastructure, or monitoring.
Never auto-executed without human review.

**Use when:**
- Cron job changes, scraper config, monitoring setup
- Infrastructure or daemon management
- Any automation that could silently break the pipeline

**Examples:**
- "Update the news scraper cron schedule"
- "Check the gateway heartbeat config"

**Execution status:**
Handoff JSON written to `shared/handoffs/ops/`. Human reviews and delegates
manually. Governed by INFRASTRUCTURE-RULES RULE-003
(no silent automation modifications).

---

## Decision flow

```
task arrives
    │
    ▼
classify_domain()          ← scored keyword matching (blunt but fast)
    │
    ├─ direct   → tier=main    (personal / ambiguous / no match)
    ├─ ops      → tier=route-only
    ├─ engineering → tier=claude
    └─ research → determine_execution_tier()
                      │
                      ├─ main indicators → tier=main
                      ├─ featherless indicators → tier=featherless
                      └─ (default) → tier=main
```

---

## What is actually executable today

| Domain      | Tier        | run_handoff.py |
|-------------|-------------|----------------|
| research    | main        | ✓ executes (news.db query + reply JSON) |
| research    | featherless | ✓ routes + logs (no live Featherless endpoint yet) |
| engineering | claude      | route-only (JSON written; human delegates to Claude) |
| ops         | route-only  | route-only (JSON written; human reviews) |
| direct      | main        | stays with main session; nothing written |

---

## Adding or adjusting tiers

1. Edit `FEATHERLESS_INDICATORS` or `MAIN_INDICATORS` in `route_task.py`
   to shift keyword thresholds.
2. Update this doc and `routing-rules.md` to match.
3. Run `python3 -m pytest orchestrator/test_orchestrator.py` to verify.

Do not add a Featherless execution path until the endpoint is tested live.
Document that test here when it is complete.
