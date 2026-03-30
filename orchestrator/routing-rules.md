# Routing Rules

Routing is done by `route_task.py` using scored keyword matching (no ML).
The main assistant is the real decision-maker; heuristics are supporting signal.

Each domain gets one point per matching keyword. Highest score wins.
Falls back to first-match on tie; falls back to `direct` on zero score.

See `model-tiers.md` for the full model-tiering policy.

---

## Domain assignments

### research
Triggers on: `news`, `current events`, `analysis`, `analyse`, `analyze`,
`summarize`, `summarise`, `geopolit`, `iran`, `headlines`, `reuters`,
`aljazeera`, `bbc`, `guardian`, `article`, `signal`, `synthesis`,
`synthesize`, `intelligence brief`, `latest developments`, `news brief`

Default context files injected: `news.db`, `shared/context/BASE-SOUL.md`,
`shared/context/BASE-AGENTS.md`

Executable: **yes** — `run_handoff.py` queries `news.db`, formats bullets and
cluster summaries, writes structured reply JSON.

Execution tier: `main` or `featherless` depending on task signals (see below).

---

### engineering
Triggers on: `code`, `test`, `refactor`, `fix bug`, `fix the`, `function`,
`class `, `repo`, `commit`, `implement`, `pytest`, `lint`, `code review`,
`review code`, `debug`, `unit test`, `module`, `traceback`, `type hint`,
`import error`, `script error`, `write a `, `add a `, `create a function`,
`create a class`

Default context files injected: `shared/context/BASE-SOUL.md`,
`shared/context/BASE-AGENTS.md`, `shared/context/INFRASTRUCTURE-RULES.md`

Executable: **route-only** — handoff JSON written to `shared/handoffs/engineering/`.
Execution requires Claude Code session (real file changes needed).

Execution tier: `claude`

---

### ops
Triggers on: `cron`, `monitor`, `monitoring`, `health check`, `healthcheck`,
`gateway`, `config`, `automation`, `infra`, `infrastructure`, `heartbeat`,
`backup`, `daemon`, `deploy`, `pipeline`, `scrape`, `scraper`,
`news scraper`, `log rotate`

Default context files injected: same as engineering.

Executable: **route-only** — ops tasks touch automation/cron/config.
Human review required before execution (INFRASTRUCTURE-RULES RULE-003).

Execution tier: `route-only`

---

### direct (main)
Everything that does not match research / engineering / ops stays with main.
Examples: personal memory, preferences, schedule, diary, reminders, goals.

No handoff is written. Task is logged with `domain=direct`.

Execution tier: `main`

---

## Model tiering within research

After domain=research is determined, `determine_execution_tier()` applies:

| Signals in task                                     | Tier        |
|-----------------------------------------------------|-------------|
| `synthesize`, `what does this mean`, `decide`, etc. | main        |
| `extract`, `classify`, `tag`, `reformat`, etc.      | featherless |
| (no strong signal)                                   | main        |

See `FEATHERLESS_INDICATORS` and `MAIN_INDICATORS` in `route_task.py` for
the full keyword lists.

---

## Persona assignment

Persona is chosen by highest-scoring keyword match (after domain is determined).
No persona is assigned for `direct` domain or when no keywords match.

| Persona              | Keywords                                                        |
|----------------------|-----------------------------------------------------------------|
| news-analyst         | news, iran, geopolit, headlines, reuters, aljazeera, bbc, guardian, current events, intelligence brief, latest developments, news brief |
| research-synthesizer | synthesize, synthesis, summarize, summarise, analysis, signal, research |
| code-reviewer        | review, audit, code quality, check code                         |
| test-writer          | test, pytest, unit test, coverage                               |
| prompt-engineer      | prompt, system prompt, instruction, template                    |

---

## Privacy constraints

- `root MEMORY.md` (`MEMORY.md` in workspace root) is **never** loaded by
  sub-agents or `run_handoff.py`. It is main-session only (RULE-004).
  Enforced in `run_handoff.py` via `is_root_memory()` which resolves paths
  before comparing — path traversal attacks blocked.
- Handoff context is limited to files explicitly listed in `context_files`.
- Personal/schedule tasks stay on `direct` so they never leave the main session.

---

## Execution status summary

| Domain      | route_task.py         | run_handoff.py                                  |
|-------------|----------------------|-------------------------------------------------|
| research    | writes JSON + tier   | executes (news.db query + reply JSON)            |
| engineering | writes JSON + tier   | route-only (prints path; needs Claude Code)      |
| ops         | writes JSON + tier   | route-only (prints path; needs human review)     |
| direct      | logs only            | N/A                                              |

---

## Routing decision fields

`route_task.py` now produces these fields in the handoff JSON and task log:

```
domain          — research | engineering | ops | direct
execution_tier  — main | featherless | claude | route-only
persona         — assigned persona (or null)
auto_execute_safe — bool: whether run_handoff.py may execute without review
routing_rationale — human-readable explanation of why this tier was chosen
```

---

## CLI flags

```
--dry-run         Print routing decision without writing any files
--force-domain    Override domain classification
--force-persona   Override persona selection
--force-tier      Override execution tier
```

---

## Adding new rules

Edit `DOMAIN_RULES`, `PERSONA_RULES`, `FEATHERLESS_INDICATORS`, or
`MAIN_INDICATORS` in `route_task.py`.
Rules are plain Python lists — no config format, no ML.
Update this doc and re-run `python3 -m pytest orchestrator/test_orchestrator.py`.

---

## Current limitations

1. **No LLM call** — `run_handoff.py` returns raw structured data from
   `news.db`. Strategic synthesis is deferred to the main session or a future
   Claude API integration.
2. **Featherless route/spec-only** — tiering logic is implemented and the
   handoff JSON encodes `execution_tier: featherless`, but direct Featherless
   API execution is not wired up until the endpoint is tested live.
3. **Engineering/ops are route-only** — modifying code or infra automatically
   is unsafe without review.
4. **Keyword matching is blunt** — use `--force-domain` to override when
   ambiguous tasks hit the wrong domain.
5. **No handoff cleanup** — old `pending` handoffs accumulate. A future
   maintenance script could archive done/stale ones.
