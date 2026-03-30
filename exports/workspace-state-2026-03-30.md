# Workspace State Snapshot (2026-03-30)

## Live Core Files
- SOUL.md
- AGENTS.md
- USER.md
- IDENTITY.md
- MEMORY.md
- HEARTBEAT.md

## Active Automation
- news scraper cron: every 30 min
- news healthcheck cron: hourly at :15
- reminder scripts exist but should not be changed silently

## Important Operational Rules
- Reminders must be strictly pre-event only
- Never kill Claude Code unless Shahjalal explicitly says so
- Do not silently modify automation/scheduling

## Current Architecture Assets
- shared/context/
- shared/handoffs/
- personas/
- templates/
- AGENT-ARCHITECTURE-PLAN.md

## Gateway / Notify Status (updated 2026-03-30 ~22:10 GMT+8)
- openclaw.json gateway.bind was "tailscale" → changed to "loopback"; gateway restarted at 20:24 GMT+8
- Gateway now listening on ws://127.0.0.1:18789 (loopback) — verified working
- `openclaw system event --text "..." --mode now` returns ok, exit 0
- Port 2222 is SSH; not related to OpenClaw gateway
