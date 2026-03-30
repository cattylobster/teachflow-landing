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

## Current Known Constraint
- Port 2222 is open, but OpenClaw gateway is not exposed there
- OpenClaw gateway is listening on tailnet IP:18789, so local loopback notify hooks may fail depending on bind/routing
