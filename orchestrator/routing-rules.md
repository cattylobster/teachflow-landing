# Routing Rules

Routing is done by `route_task.py` using simple keyword matching (no ML).
First matching rule wins. Rules are ordered: research → engineering → ops → direct.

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

---

### engineering
Triggers on: `code`, `test`, `refactor`, `fix bug`, `fix the`, `function`,
`class `, `repo`, `commit`, `implement`, `pytest`, `lint`, `code review`,
`review code`, `debug`, `unit test`, `module`, `traceback`, `type hint`,
`import error`, `script error`, `write a `, `add a `, `create a function`,
`create a class`

Default context files injected: `shared/context/BASE-SOUL.md`,
`shared/context/BASE-AGENTS.md`, `shared/context/INFRASTRUCTURE-RULES.md`

Executable: **route-only** — handoff JSON is written to `shared/handoffs/engineering/`.
Execution requires a human or future Claude agent session.

---

### ops
Triggers on: `cron`, `monitor`, `monitoring`, `health check`, `healthcheck`,
`gateway`, `config`, `automation`, `infra`, `infrastructure`, `heartbeat`,
`backup`, `daemon`, `deploy`, `pipeline`, `scrape`, `scraper`,
`news scraper`, `log rotate`

Default context files injected: same as engineering.

Executable: **route-only** — same reasoning as engineering. Ops tasks touch
automation, cron, and config and must not be auto-executed without review.

---

### direct (main)
Everything that does not match research / engineering / ops stays with main.
Examples: personal memory, preferences, schedule, diary, reminders, goals.

No handoff is written. The task is logged with `domain=direct`.

---

## Persona assignment

Persona is chosen by the first keyword match in the task string (after domain
is determined). If no match, no persona is assigned.

| Persona              | Keywords                                              |
|----------------------|-------------------------------------------------------|
| news-analyst         | news, iran, geopolit, headlines, reuters, aljazeera, bbc, guardian, current events, intelligence brief, latest developments, news brief |
| research-synthesizer | synthesize, synthesis, summarize, summarise, analysis, signal, research |
| code-reviewer        | review, audit, code quality, check code               |
| test-writer          | test, pytest, unit test, coverage                     |
| prompt-engineer      | prompt, system prompt, instruction, template          |

---

## Privacy constraints

- `root MEMORY.md` (`MEMORY.md` in workspace root) is **never** loaded by
  sub-agents or `run_handoff.py`. It is main-session only (INFRASTRUCTURE-RULES RULE-004).
- Handoff context is limited to files explicitly listed in `context_files`.
- Personal/schedule tasks stay on `direct` so they never leave the main session.

---

## Execution status summary

| Domain      | route_task.py | run_handoff.py |
|-------------|---------------|----------------|
| research    | writes JSON   | executes (news.db query + reply) |
| engineering | writes JSON   | route-only (prints path, no execution) |
| ops         | writes JSON   | route-only (prints path, no execution) |
| direct      | logs only     | N/A |

---

## Adding new rules

Edit the `DOMAIN_RULES` and `PERSONA_RULES` lists in `route_task.py`.
Rules are plain Python lists — no config format, no ML, no magic.
Keep them ordered (first match wins) and document changes here.

---

## Current limitations

1. **No LLM call** — `run_handoff.py` returns raw structured data from
   `news.db`. Strategic synthesis (e.g. "what does this mean?") is left for a
   future agent that can call the Claude API.
2. **Engineering/ops are route-only** — modifying code or infra automatically
   is unsafe without review. Future work can add a bounded executor for
   low-risk ops tasks (read-only health checks).
3. **Keyword matching is blunt** — ambiguous tasks (e.g. "fix the news
   scraper") hit `engineering` before `ops`. Use `--force-domain` to override.
4. **No deduplication of handoff IDs** — IDs are timestamp-based (second
   resolution). Rapid back-to-back calls within the same second will collide.
5. **No handoff cleanup** — old `pending` handoffs accumulate. A future
   maintenance script could archive done/stale ones.
