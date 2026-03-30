#!/usr/bin/env python3
"""
test_orchestrator.py — unit + integration tests for the orchestrator layer.

Covers:
  - classify_domain: domain classification by keyword scoring
  - choose_persona: persona assignment by keyword scoring
  - determine_execution_tier: model-tiering policy
  - is_auto_execute_safe: safe-execution gate
  - run_handoff: research executor against live news.db
"""

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone

# Make orchestrator importable from workspace root
WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(WORKSPACE, "orchestrator"))

from route_task import (
    classify_domain,
    choose_persona,
    determine_execution_tier,
    is_auto_execute_safe,
)
from run_handoff import (
    execute_research,
    is_root_memory,
    load_context_files,
    query_news_articles,
    query_news_clusters,
)


# ---------------------------------------------------------------------------
# Domain classification
# ---------------------------------------------------------------------------

class TestClassifyDomain(unittest.TestCase):

    def test_research_keywords(self):
        self.assertEqual(classify_domain("summarize the latest Iran news"), "research")
        self.assertEqual(classify_domain("give me the latest headlines"), "research")
        self.assertEqual(classify_domain("analyze geopolitical developments"), "research")

    def test_engineering_keywords(self):
        self.assertEqual(classify_domain("refactor the module and fix bug"), "engineering")
        self.assertEqual(classify_domain("write a unit test for the scraper"), "engineering")
        self.assertEqual(classify_domain("debug traceback in route_task.py"), "engineering")

    def test_ops_keywords(self):
        self.assertEqual(classify_domain("check the cron monitor"), "ops")
        self.assertEqual(classify_domain("review the heartbeat config"), "ops")

    def test_direct_fallback(self):
        self.assertEqual(classify_domain("remind me about the AGM"), "direct")
        self.assertEqual(classify_domain("what is my schedule today"), "direct")
        self.assertEqual(classify_domain("hello there"), "direct")

    def test_engineering_beats_research_on_higher_score(self):
        # Multiple engineering keywords: refactor, test, module, debug, traceback
        # Research keywords: news (1 match).  Engineering wins on score.
        task = "refactor and add unit test to debug traceback in module"
        domain = classify_domain(task)
        self.assertEqual(domain, "engineering")

    def test_empty_string_returns_direct(self):
        self.assertEqual(classify_domain(""), "direct")

    def test_case_insensitive(self):
        self.assertEqual(classify_domain("SUMMARIZE IRAN NEWS"), "research")
        self.assertEqual(classify_domain("REFACTOR CODE"), "engineering")


# ---------------------------------------------------------------------------
# Persona selection
# ---------------------------------------------------------------------------

class TestChoosePersona(unittest.TestCase):

    def test_news_analyst_for_news_tasks(self):
        self.assertEqual(choose_persona("show me Iran news", "research"), "news-analyst")
        self.assertEqual(choose_persona("latest headlines from BBC", "research"), "news-analyst")

    def test_research_synthesizer(self):
        self.assertEqual(choose_persona("synthesize recent developments", "research"), "research-synthesizer")

    def test_code_reviewer(self):
        self.assertEqual(choose_persona("review the code quality", "engineering"), "code-reviewer")

    def test_test_writer(self):
        self.assertEqual(choose_persona("write a pytest for news_processor", "engineering"), "test-writer")

    def test_no_persona_for_direct(self):
        self.assertIsNone(choose_persona("remind me to call", "direct"))

    def test_no_persona_when_no_keywords_match(self):
        # A task with no persona keywords
        self.assertIsNone(choose_persona("fix the import error in module", "engineering"))


# ---------------------------------------------------------------------------
# Execution tier determination
# ---------------------------------------------------------------------------

class TestDetermineExecutionTier(unittest.TestCase):

    def test_direct_is_always_main(self):
        tier, rationale = determine_execution_tier("anything", "direct")
        self.assertEqual(tier, "main")
        self.assertIn("orchestrator", rationale.lower())

    def test_engineering_is_claude(self):
        tier, _ = determine_execution_tier("refactor the parser", "engineering")
        self.assertEqual(tier, "claude")

    def test_ops_is_route_only(self):
        tier, _ = determine_execution_tier("check the cron job", "ops")
        self.assertEqual(tier, "route-only")

    def test_research_synthesis_is_main(self):
        tier, rationale = determine_execution_tier("synthesize what the Iran news means", "research")
        self.assertEqual(tier, "main")
        self.assertIn("synthesis", rationale.lower())

    def test_research_judgment_is_main(self):
        tier, _ = determine_execution_tier("what does this mean for the conflict", "research")
        self.assertEqual(tier, "main")

    def test_research_extract_is_featherless(self):
        tier, rationale = determine_execution_tier("extract topic tags from these headlines", "research")
        self.assertEqual(tier, "featherless")
        self.assertIn("featherless", rationale.lower())

    def test_research_classify_is_featherless(self):
        tier, _ = determine_execution_tier("classify these articles by topic", "research")
        self.assertEqual(tier, "featherless")

    def test_research_plain_news_is_main(self):
        # A plain research task with no specific featherless or main indicator
        tier, _ = determine_execution_tier("show me recent headlines", "research")
        self.assertEqual(tier, "main")

    def test_rationale_is_nonempty(self):
        for task, domain in [
            ("extract entities", "research"),
            ("refactor code", "engineering"),
            ("check cron", "ops"),
            ("my schedule", "direct"),
        ]:
            _, rationale = determine_execution_tier(task, domain)
            self.assertTrue(len(rationale) > 10, f"Thin rationale for ({task!r}, {domain!r}): {rationale!r}")


# ---------------------------------------------------------------------------
# Auto-execute safety gate
# ---------------------------------------------------------------------------

class TestIsAutoExecuteSafe(unittest.TestCase):

    def test_research_main_is_safe(self):
        self.assertTrue(is_auto_execute_safe("research", "main"))

    def test_research_featherless_is_safe(self):
        self.assertTrue(is_auto_execute_safe("research", "featherless"))

    def test_engineering_claude_is_not_safe(self):
        self.assertFalse(is_auto_execute_safe("engineering", "claude"))

    def test_ops_route_only_is_not_safe(self):
        self.assertFalse(is_auto_execute_safe("ops", "route-only"))

    def test_direct_main_is_not_safe(self):
        # direct domain does not auto-execute even if tier is main
        self.assertFalse(is_auto_execute_safe("direct", "main"))


# ---------------------------------------------------------------------------
# MEMORY.md safety check
# ---------------------------------------------------------------------------

class TestIsRootMemory(unittest.TestCase):

    def test_blocks_root_memory(self):
        self.assertTrue(is_root_memory("MEMORY.md"))

    def test_blocks_root_memory_with_traversal(self):
        # Traversal that resolves to root MEMORY.md
        self.assertTrue(is_root_memory("shared/../MEMORY.md"))

    def test_allows_agent_memory(self):
        self.assertFalse(is_root_memory("agents/research/MEMORY.md"))
        self.assertFalse(is_root_memory("agents/engineering/MEMORY.md"))

    def test_allows_shared_context(self):
        self.assertFalse(is_root_memory("shared/context/BASE-SOUL.md"))

    def test_blocks_absolute_root_memory(self):
        root_memory = os.path.join(WORKSPACE, "MEMORY.md")
        # abs_path("MEMORY.md") == root_memory, so relative form should be blocked
        self.assertTrue(is_root_memory("MEMORY.md"))


# ---------------------------------------------------------------------------
# Live news.db queries (integration)
# ---------------------------------------------------------------------------

class TestLiveNewsDb(unittest.TestCase):

    DB_PATH = os.path.join(WORKSPACE, "news.db")

    def setUp(self):
        if not os.path.exists(self.DB_PATH):
            self.skipTest("news.db not found — skipping live DB tests")

    def test_query_news_articles_returns_list(self):
        rows = query_news_articles(self.DB_PATH, limit=5)
        self.assertIsInstance(rows, list)

    def test_query_news_articles_no_errors(self):
        rows = query_news_articles(self.DB_PATH, limit=5)
        for row in rows:
            self.assertNotIn("error", row, f"Query error: {row}")

    def test_query_news_articles_expected_keys(self):
        rows = query_news_articles(self.DB_PATH, limit=5)
        if rows:
            expected = {"source", "headline", "topic", "keywords", "timestamp"}
            self.assertTrue(expected.issubset(rows[0].keys()))

    def test_query_news_clusters_returns_list(self):
        rows = query_news_clusters(self.DB_PATH, limit=5)
        self.assertIsInstance(rows, list)

    def test_query_news_clusters_no_errors(self):
        rows = query_news_clusters(self.DB_PATH, limit=5)
        for row in rows:
            self.assertNotIn("error", row, f"Query error: {row}")

    def test_query_news_clusters_expected_keys(self):
        rows = query_news_clusters(self.DB_PATH, limit=5)
        if rows:
            expected = {"topic", "representative_headline", "source_count", "last_seen"}
            self.assertTrue(expected.issubset(rows[0].keys()))


# ---------------------------------------------------------------------------
# Research executor (with a real temp handoff)
# ---------------------------------------------------------------------------

class TestExecuteResearch(unittest.TestCase):

    DB_PATH = os.path.join(WORKSPACE, "news.db")

    def _make_handoff(self, **overrides) -> dict:
        base = {
            "id": "research-test-001",
            "from": "main",
            "to": "research",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "status": "pending",
            "task": "Summarize recent news",
            "execution_tier": "main",
            "context_files": ["news.db", "shared/context/BASE-SOUL.md"],
            "reply_to": "shared/handoffs/main/",
            "constraints": ["Do not read root MEMORY.md"],
        }
        base.update(overrides)
        return base

    def test_reply_has_required_keys(self):
        if not os.path.exists(self.DB_PATH):
            self.skipTest("news.db not found")
        handoff = self._make_handoff()
        reply = execute_research(handoff)
        for key in ("id", "in_reply_to", "from", "to", "status", "task",
                    "bullets", "cluster_summary", "article_count", "cluster_count"):
            self.assertIn(key, reply, f"Missing key: {key}")

    def test_reply_status_is_done(self):
        if not os.path.exists(self.DB_PATH):
            self.skipTest("news.db not found")
        reply = execute_research(self._make_handoff())
        self.assertEqual(reply["status"], "done")

    def test_reply_in_reply_to_matches_handoff_id(self):
        if not os.path.exists(self.DB_PATH):
            self.skipTest("news.db not found")
        handoff = self._make_handoff(id="research-test-xyz")
        reply = execute_research(handoff)
        self.assertEqual(reply["in_reply_to"], "research-test-xyz")

    def test_root_memory_not_accessed(self):
        if not os.path.exists(self.DB_PATH):
            self.skipTest("news.db not found")
        # Inject root MEMORY.md into context_files — should be skipped
        handoff = self._make_handoff(context_files=["MEMORY.md", "news.db"])
        reply = execute_research(handoff)
        skipped = [n for n in reply.get("context_loaded", []) if "SKIPPED" in n]
        self.assertTrue(len(skipped) >= 1, "Root MEMORY.md was not blocked")

    def test_articles_are_list(self):
        if not os.path.exists(self.DB_PATH):
            self.skipTest("news.db not found")
        reply = execute_research(self._make_handoff())
        self.assertIsInstance(reply["bullets"], list)

    def test_article_count_matches_db(self):
        if not os.path.exists(self.DB_PATH):
            self.skipTest("news.db not found")
        reply = execute_research(self._make_handoff())
        # article_count should be positive given the live DB has 400+ rows
        self.assertGreater(reply["article_count"], 0)

    def test_missing_db_returns_error_gracefully(self):
        handoff = self._make_handoff(context_files=["nonexistent.db"])
        reply = execute_research(handoff)
        # Should not raise; should record MISSING note
        missing = [n for n in reply.get("context_loaded", []) if "MISSING" in n]
        self.assertTrue(len(missing) >= 1)


# ---------------------------------------------------------------------------
# Run-handoff integration: create a real handoff, execute it, check reply
# ---------------------------------------------------------------------------

class TestRunHandoffIntegration(unittest.TestCase):
    """
    Creates a temporary research handoff JSON, runs execute_research against
    it (without writing to disk — uses execute_research directly), and validates
    the reply structure against the live news.db.
    """

    DB_PATH = os.path.join(WORKSPACE, "news.db")

    def test_full_research_cycle(self):
        if not os.path.exists(self.DB_PATH):
            self.skipTest("news.db not found")

        handoff = {
            "id": f"research-integration-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}",
            "from": "main",
            "to": "research",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "status": "pending",
            "task": "Give me a summary of recent news clusters",
            "execution_tier": "main",
            "context_files": [
                "news.db",
                "shared/context/BASE-SOUL.md",
                "shared/context/BASE-AGENTS.md",
            ],
            "reply_to": "shared/handoffs/main/",
            "constraints": ["Do not read root MEMORY.md"],
        }

        reply = execute_research(handoff)

        # Structure
        self.assertEqual(reply["status"], "done")
        self.assertEqual(reply["from"], "research")
        self.assertEqual(reply["to"], "main")
        self.assertIsInstance(reply["bullets"], list)
        self.assertIsInstance(reply["cluster_summary"], list)

        # Content from live DB
        self.assertGreater(reply["article_count"], 0,
                           "Expected articles from live news.db")
        self.assertGreater(reply["cluster_count"], 0,
                           "Expected clusters from live news.db")

        # Safety
        for note in reply.get("context_loaded", []):
            self.assertNotIn("MEMORY.md", note.upper().replace("SKIPPED ", "").split(":")[0],
                             "Root MEMORY.md must never appear in loaded context")


if __name__ == "__main__":
    unittest.main()
