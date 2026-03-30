#!/usr/bin/env python3
"""
run_handoff.py — bounded executor for research-domain handoffs.

Reads a handoff JSON, loads permitted context files, queries news.db if present,
and writes a structured reply artifact to the reply_to path.

Supported domains:
  research   — fully executable (queries news.db, writes reply JSON)
  engineering — route-only (handoff JSON is ready; no auto-execution)
  ops         — route-only (handoff JSON is ready; no auto-execution)

Usage:
    python orchestrator/run_handoff.py shared/handoffs/research/<id>.json
"""

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone

WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def abs_path(relative: str) -> str:
    return os.path.join(WORKSPACE, relative)


# ---------------------------------------------------------------------------
# news.db helpers
# ---------------------------------------------------------------------------

def query_news_articles(db_path: str, limit: int = 20) -> list[dict]:
    """Return recent non-duplicate articles from news_articles table."""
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
    except Exception as exc:
        return [{"error": str(exc)}]


def query_news_clusters(db_path: str, limit: int = 10) -> list[dict]:
    """Return recent clusters for topic-level context."""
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
    except Exception as exc:
        return [{"error": str(exc)}]


# ---------------------------------------------------------------------------
# Context loading
# ---------------------------------------------------------------------------

def load_context_files(context_files: list[str]) -> tuple[list[dict], list[dict], list[str]]:
    """
    Returns (articles, clusters, notes).
    Only reads files listed in the handoff — never reads root MEMORY.md.
    """
    articles: list[dict] = []
    clusters: list[dict] = []
    notes: list[str] = []

    for cf in context_files:
        # Hard safety check — never read root MEMORY.md
        if cf == "MEMORY.md" or cf.endswith("/MEMORY.md") and not cf.startswith("shared/"):
            notes.append(f"SKIPPED {cf} — root MEMORY.md is off-limits")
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
        "context_loaded": ctx_notes,
        "bullets": bullets,
        "cluster_summary": cluster_summary,
        "article_count": len(articles),
        "notes": [
            "Executed by run_handoff.py (bounded research executor)",
            "Root MEMORY.md not accessed",
            f"{len(articles)} articles queried from news.db",
        ],
    }
    return reply


# ---------------------------------------------------------------------------
# Reply writer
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
    parser = argparse.ArgumentParser(description="Execute a bounded handoff.")
    parser.add_argument("handoff_file", help="Path to the handoff JSON (relative or absolute)")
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

    print(f"run_handoff: {handoff_id} → domain={domain}")

    if domain == "research":
        reply = execute_research(handoff)
        reply_path = write_reply(handoff, reply)
        mark_done(handoff, handoff_path)

        print(f"  status:        done")
        print(f"  reply written: {reply_path}")
        print(f"  articles:      {reply.get('article_count', 0)}")
        print(f"  bullets ({len(reply.get('bullets', []))}):")
        for b in reply.get("bullets", []):
            print(f"    - {b}")
        if reply.get("cluster_summary"):
            print(f"  clusters ({len(reply['cluster_summary'])}):")
            for c in reply["cluster_summary"]:
                print(f"    - {c}")

    elif domain in ("engineering", "ops"):
        print(f"  status: route-only")
        print(f"  note:   {domain} domain is not auto-executable yet.")
        print(f"          Handoff JSON ready at: {handoff_path}")
        print(f"          Open it and delegate to a human or future agent.")

    else:
        print(f"  error: unknown domain '{domain}'", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
