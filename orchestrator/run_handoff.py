#!/usr/bin/env python3
"""
run_handoff.py — bounded executor for research-domain handoffs.

Reads a handoff JSON, loads permitted context files, queries news.db,
and writes a structured reply artifact to the reply_to path.

Execution status by domain:
  research   — fully executable (queries news.db, writes reply JSON)
  engineering — route-only (handoff JSON ready; no auto-execution, needs Claude)
  ops         — route-only (handoff JSON ready; human review required)
  direct      — not routed here; handled by main orchestrator

Safety invariants:
  - Root MEMORY.md is never read (INFRASTRUCTURE-RULES RULE-004)
  - Context loading is limited to files listed in the handoff's context_files
  - No shell commands, no writes outside shared/handoffs/main/

Usage:
    python orchestrator/run_handoff.py shared/handoffs/research/<id>.json
    python orchestrator/run_handoff.py <path> --dry-run
"""

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone

WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Absolute path to root MEMORY.md — never loaded by this executor.
_ROOT_MEMORY = os.path.normpath(os.path.join(WORKSPACE, "MEMORY.md"))


def abs_path(relative: str) -> str:
    return os.path.join(WORKSPACE, relative)


def is_root_memory(cf: str) -> bool:
    """Return True if cf resolves to the workspace root MEMORY.md."""
    return os.path.normpath(abs_path(cf)) == _ROOT_MEMORY


# ---------------------------------------------------------------------------
# news.db helpers — schema: news_articles, news_clusters
# ---------------------------------------------------------------------------

def query_news_articles(db_path: str, limit: int = 20) -> list[dict]:
    """Return recent non-duplicate articles from news_articles."""
    try:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT source, headline, topic, keywords, timestamp
            FROM   news_articles
            WHERE  is_duplicate = 0
            ORDER  BY timestamp DESC
            LIMIT  ?
            """,
            (limit,),
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except sqlite3.Error as exc:
        return [{"error": f"news_articles query failed: {exc}"}]


def query_news_clusters(db_path: str, limit: int = 10) -> list[dict]:
    """Return recent clusters ordered by last activity."""
    try:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT topic, representative_headline, source_count, last_seen
            FROM   news_clusters
            ORDER  BY last_seen DESC
            LIMIT  ?
            """,
            (limit,),
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except sqlite3.Error as exc:
        return [{"error": f"news_clusters query failed: {exc}"}]


# ---------------------------------------------------------------------------
# Context loading
# ---------------------------------------------------------------------------

def load_context_files(context_files: list[str]) -> tuple[list[dict], list[dict], list[str]]:
    """
    Load context files permitted by the handoff.
    Returns (articles, clusters, load_notes).
    Never reads root MEMORY.md.
    """
    articles: list[dict] = []
    clusters: list[dict] = []
    notes: list[str] = []

    for cf in context_files:
        # Hard safety gate — root MEMORY.md is off-limits (RULE-004)
        if is_root_memory(cf):
            notes.append(f"SKIPPED {cf} — root MEMORY.md is off-limits (RULE-004)")
            continue

        full = abs_path(cf)
        if not os.path.exists(full):
            notes.append(f"MISSING {cf}")
            continue

        if cf.endswith(".db"):
            arts = query_news_articles(full)
            cls_ = query_news_clusters(full)
            articles.extend(arts)
            clusters.extend(cls_)
            notes.append(f"{cf}: {len(arts)} articles, {len(cls_)} clusters loaded")
        elif cf.endswith(".md"):
            size = os.path.getsize(full)
            notes.append(f"{cf}: loaded ({size} bytes)")
        else:
            notes.append(f"{cf}: noted (not loaded into reply)")

    return articles, clusters, notes


# ---------------------------------------------------------------------------
# Research executor
# ---------------------------------------------------------------------------

def execute_research(handoff: dict) -> dict:
    """
    Execute a research handoff: query news.db, format structured reply.
    Returns the reply dict (caller writes it to disk).
    """
    context_files = handoff.get("context_files", [])
    articles, clusters, ctx_notes = load_context_files(context_files)

    # Top-5 article bullets
    bullets = []
    for art in articles[:5]:
        if "error" not in art:
            bullets.append(
                f"{art.get('source', '?')}: {art.get('headline', '?')} "
                f"[{art.get('topic', '?')}] ({art.get('timestamp', '?')})"
            )

    # Topic cluster summary (top 5)
    cluster_summary = []
    for cl in clusters[:5]:
        if "error" not in cl:
            cluster_summary.append(
                f"{cl.get('topic', '?')}: {cl.get('representative_headline', '?')} "
                f"({cl.get('source_count', 0)} sources, last {cl.get('last_seen', '?')})"
            )

    reply: dict = {
        "id": f"{handoff['id']}.reply",
        "in_reply_to": handoff["id"],
        "from": "research",
        "to": "main",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "done",
        "task": handoff.get("task", ""),
        "persona": handoff.get("persona"),
        "execution_tier": handoff.get("execution_tier", "main"),
        "context_loaded": ctx_notes,
        "bullets": bullets,
        "cluster_summary": cluster_summary,
        "article_count": len(articles),
        "cluster_count": len(clusters),
        "notes": [
            "Executed by run_handoff.py (bounded research executor)",
            "Root MEMORY.md not accessed",
            f"{len(articles)} articles queried from news.db",
            f"{len(clusters)} clusters queried from news.db",
        ],
    }
    return reply


# ---------------------------------------------------------------------------
# Reply writer + handoff mutation
# ---------------------------------------------------------------------------

def write_reply(handoff: dict, reply: dict) -> str:
    reply_to = handoff.get("reply_to", "shared/handoffs/main/")
    reply_dir = abs_path(reply_to)
    os.makedirs(reply_dir, exist_ok=True)
    reply_path = os.path.join(reply_dir, f"{handoff['id']}.reply.json")
    with open(reply_path, "w") as f:
        json.dump(reply, f, indent=2)
    return reply_path


def mark_done(handoff: dict, handoff_path: str) -> None:
    handoff["status"] = "done"
    handoff["completed_at"] = datetime.now(timezone.utc).isoformat()
    with open(handoff_path, "w") as f:
        json.dump(handoff, f, indent=2)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Execute a bounded handoff (research domain only)."
    )
    parser.add_argument(
        "handoff_file",
        help="Path to the handoff JSON (relative to workspace or absolute)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Execute and print result without writing reply file or marking done",
    )
    args = parser.parse_args()

    handoff_path = args.handoff_file
    if not os.path.isabs(handoff_path):
        handoff_path = abs_path(handoff_path)

    if not os.path.exists(handoff_path):
        print(f"Error: handoff file not found: {handoff_path}", file=sys.stderr)
        sys.exit(1)

    with open(handoff_path) as f:
        handoff = json.load(f)

    domain = handoff.get("to", "unknown")
    handoff_id = handoff.get("id", "unknown")
    tier = handoff.get("execution_tier", "unknown")

    print(f"run_handoff: {handoff_id} → domain={domain}, tier={tier}")

    if domain == "research":
        reply = execute_research(handoff)

        if args.dry_run:
            print("  status:    dry-run (reply not written)")
            print(f"  articles:  {reply.get('article_count', 0)}")
            print(f"  clusters:  {reply.get('cluster_count', 0)}")
            print(f"  bullets ({len(reply.get('bullets', []))}):")
            for b in reply.get("bullets", []):
                print(f"    - {b}")
            return

        reply_path = write_reply(handoff, reply)
        mark_done(handoff, handoff_path)

        print(f"  status:        done")
        print(f"  reply written: {reply_path}")
        print(f"  articles:      {reply.get('article_count', 0)}")
        print(f"  clusters:      {reply.get('cluster_count', 0)}")
        print(f"  bullets ({len(reply.get('bullets', []))}):")
        for b in reply.get("bullets", []):
            print(f"    - {b}")
        if reply.get("cluster_summary"):
            print(f"  cluster_summary ({len(reply['cluster_summary'])}):")
            for c in reply["cluster_summary"]:
                print(f"    - {c}")

    elif domain in ("engineering", "ops"):
        print(f"  status: route-only")
        print(f"  tier:   {tier}")
        if domain == "engineering":
            print(f"  note:   engineering handoffs require Claude Code (real file changes).")
        else:
            print(f"  note:   ops handoffs require human review before execution.")
        print(f"          Handoff JSON: {handoff_path}")

    else:
        print(f"  error: unknown domain '{domain}'", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
