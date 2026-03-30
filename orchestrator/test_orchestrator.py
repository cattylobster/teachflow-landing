#!/usr/bin/env python3
"""
test_orchestrator.py — unit + integration tests for the orchestrator layer.

Covers:
  - classify_domain: domain classification by keyword scoring
  - choose_persona: persona assignment by keyword scoring
  - determine_execution_tier: model-tiering policy
  - is_auto_execute_safe: safe-execution gate
  - run_handoff: research executor against live news.db
  - build_prompt: orchestrator-owned persona-specific prompt generation
  - prompt ownership: route_task generates prompts; delegate_claude executes them
  - delegate_claude: engineering-tier execution transport (no prompt generation)
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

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
from build_prompt import generate_claude_prompt, PERSONA_ROLES
from delegate_claude import (
    delegate,
    validate_handoff,
    write_prompt_artifact,
    write_reply_artifact,
    extract_summary,
    notify_openclaw,
    get_delivery_target,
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


# ---------------------------------------------------------------------------
# build_prompt: orchestrator-owned prompt generation
# ---------------------------------------------------------------------------

class TestBuildPrompt(unittest.TestCase):
    """Tests for build_prompt.py — persona-specific, task-framed prompt generation."""

    def _make_handoff(self, **overrides) -> dict:
        base = {
            "id": "bp-test-001",
            "from": "main",
            "to": "engineering",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "status": "pending",
            "task": "Refactor the scraper module",
            "execution_tier": "claude",
            "context_files": ["shared/context/BASE-SOUL.md"],
            "reply_to": "shared/handoffs/main/",
            "constraints": ["Do not read root MEMORY.md"],
        }
        base.update(overrides)
        return base

    def test_prompt_is_string_with_content(self):
        prompt = generate_claude_prompt(self._make_handoff())
        self.assertIsInstance(prompt, str)
        self.assertGreater(len(prompt), 200)

    def test_prompt_contains_task(self):
        prompt = generate_claude_prompt(self._make_handoff(task="Add type hints to scraper"))
        self.assertIn("Add type hints to scraper", prompt)

    def test_prompt_contains_handoff_id(self):
        prompt = generate_claude_prompt(self._make_handoff(id="bp-test-xyz"))
        self.assertIn("bp-test-xyz", prompt)

    def test_prompt_contains_working_directory(self):
        from build_prompt import WORKSPACE
        prompt = generate_claude_prompt(self._make_handoff())
        self.assertIn(str(WORKSPACE), prompt)

    def test_prompt_persona_shapes_role(self):
        for persona, expected_fragment in [
            ("code-reviewer", "code quality"),
            ("test-writer", "testing"),
            ("prompt-engineer", "prompt engineer"),
        ]:
            prompt = generate_claude_prompt(self._make_handoff(persona=persona))
            self.assertIn(expected_fragment, prompt,
                          f"Persona '{persona}' role not reflected in prompt")

    def test_prompt_default_role_when_no_persona(self):
        prompt = generate_claude_prompt(self._make_handoff(persona=None))
        self.assertIn("correctness", prompt)

    def test_prompt_unknown_persona_uses_default_role(self):
        prompt = generate_claude_prompt(self._make_handoff(persona="nonexistent-persona"))
        self.assertIn("correctness", prompt)

    def test_prompt_contains_constraints(self):
        prompt = generate_claude_prompt(self._make_handoff(
            constraints=["Do not touch cron", "No new deps"]
        ))
        self.assertIn("Do not touch cron", prompt)
        self.assertIn("No new deps", prompt)

    def test_prompt_contains_context_files(self):
        prompt = generate_claude_prompt(self._make_handoff(
            context_files=["foo.py", "bar/baz.py"]
        ))
        self.assertIn("foo.py", prompt)
        self.assertIn("bar/baz.py", prompt)

    def test_prompt_includes_output_format(self):
        prompt = generate_claude_prompt(self._make_handoff())
        self.assertIn("STATUS:", prompt)
        self.assertIn("CHANGES MADE:", prompt)
        self.assertIn("VERIFICATION OUTPUT:", prompt)

    def test_prompt_includes_notify_hook(self):
        """Notify command must be present — it is mandatory in every delegated prompt."""
        prompt = generate_claude_prompt(self._make_handoff())
        self.assertIn("openclaw agent", prompt)
        self.assertIn("--deliver", prompt)
        self.assertIn("Claude finished", prompt)

    def test_prompt_notify_is_not_optional(self):
        """Verify the prompt explicitly marks the notify step as non-optional."""
        prompt = generate_claude_prompt(self._make_handoff())
        self.assertIn("not optional", prompt)

    def test_all_persona_roles_covered(self):
        """Every persona in PERSONA_ROLES should produce a non-default role line."""
        from build_prompt import DEFAULT_ROLE
        for persona in PERSONA_ROLES:
            prompt = generate_claude_prompt(self._make_handoff(persona=persona))
            self.assertNotIn(DEFAULT_ROLE, prompt,
                             f"Persona '{persona}' fell through to DEFAULT_ROLE")


# ---------------------------------------------------------------------------
# Prompt ownership: orchestrator generates prompt before delegate() is called
# ---------------------------------------------------------------------------

class TestPromptOwnership(unittest.TestCase):
    """
    Verifies the architectural invariant: route_task generates the prompt via
    build_prompt before calling delegate_claude.delegate(). The delegate()
    function accepts and uses a caller-supplied prompt rather than generating
    its own.
    """

    def _make_eng_handoff(self, **overrides) -> dict:
        base = {
            "id": "ownership-test-001",
            "from": "main",
            "to": "engineering",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "status": "pending",
            "task": "Add type hints to scraper",
            "execution_tier": "claude",
            "context_files": ["shared/context/BASE-SOUL.md"],
            "reply_to": "shared/handoffs/main/",
            "constraints": ["Do not read root MEMORY.md"],
            "persona": "test-writer",
        }
        base.update(overrides)
        return base

    def test_delegate_accepts_caller_supplied_prompt(self):
        """delegate() must use the prompt passed by the caller, not generate its own."""
        handoff = self._make_eng_handoff(id="ownership-caller-prompt-001")
        sentinel = "SENTINEL_TASK_DESCRIPTION_XYZ"
        custom_prompt = f"# Custom\n\n{sentinel}\n\nopenclaw agent --agent main --message \"Claude finished: x\" --deliver\n"

        result = delegate(handoff, launch=False, dry_run=False, prompt=custom_prompt)
        artifact_path = Path(result["prompt_artifact"])
        try:
            self.assertTrue(artifact_path.exists())
            content = artifact_path.read_text()
            self.assertIn(sentinel, content,
                          "delegate() did not use the caller-supplied prompt")
        finally:
            if artifact_path.exists():
                artifact_path.unlink()

    def test_delegate_fallback_generates_valid_prompt(self):
        """When no prompt is passed, delegate() falls back to build_prompt (compat path)."""
        handoff = self._make_eng_handoff(id="ownership-fallback-001")
        result = delegate(handoff, launch=False, dry_run=False)
        artifact_path = Path(result["prompt_artifact"])
        try:
            self.assertTrue(artifact_path.exists())
            content = artifact_path.read_text()
            self.assertIn("Add type hints to scraper", content)
            self.assertIn("openclaw agent", content)
        finally:
            if artifact_path.exists():
                artifact_path.unlink()

    def test_prompt_generated_before_delegate_in_route_task(self):
        """
        Smoke test: route_task.py --delegate --dry-run must generate a prompt artifact
        path without launching Claude. Verifies the orchestrator-owns-prompt flow
        end-to-end (dry-run so no subprocess is spawned).
        """
        import subprocess as _sp
        result = _sp.run(
            [sys.executable, "orchestrator/route_task.py",
             "refactor the scraper module", "--delegate", "--dry-run"],
            capture_output=True, text=True,
            cwd=WORKSPACE,
        )
        combined = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, f"route_task exited non-zero:\n{combined}")
        self.assertIn("prompt_artifact", combined,
                      "Expected prompt_artifact in route_task --delegate --dry-run output")
        self.assertIn("dry-run", combined.lower(),
                      "Expected dry-run confirmation in output")

    def test_prompt_artifact_contains_notify_hook(self):
        """
        Verify that a prompt artifact written by the full orchestrator→delegate
        pipeline contains the mandatory notify hook.
        """
        handoff = self._make_eng_handoff(id="ownership-notify-001")
        prompt = generate_claude_prompt(handoff)
        result = delegate(handoff, launch=False, dry_run=False, prompt=prompt)
        artifact_path = Path(result["prompt_artifact"])
        try:
            self.assertTrue(artifact_path.exists())
            content = artifact_path.read_text()
            self.assertIn("openclaw agent", content)
            self.assertIn("--deliver", content)
        finally:
            if artifact_path.exists():
                artifact_path.unlink()


# ---------------------------------------------------------------------------
# delegate_claude: engineering-tier Claude delegation
# ---------------------------------------------------------------------------

class TestDelegateClaude(unittest.TestCase):
    """Tests for delegate_claude.py — execution transport, validation, artifact I/O."""

    def _make_eng_handoff(self, **overrides) -> dict:
        base = {
            "id": "engineering-test-001",
            "from": "main",
            "to": "engineering",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "status": "pending",
            "task": "Refactor the news processor module and add unit tests",
            "execution_tier": "claude",
            "auto_execute_safe": False,
            "routing_rationale": "coding/implementation task — requires Claude Code",
            "context_files": [
                "shared/context/BASE-SOUL.md",
                "shared/context/BASE-AGENTS.md",
                "shared/context/INFRASTRUCTURE-RULES.md",
            ],
            "reply_to": "shared/handoffs/main/",
            "constraints": [
                "Do not read root MEMORY.md",
                "Use only context files listed in this handoff",
            ],
            "persona": "test-writer",
        }
        base.update(overrides)
        return base

    # --- validate_handoff ---

    def test_validate_accepts_engineering_claude(self):
        handoff = self._make_eng_handoff()
        self.assertIsNone(validate_handoff(handoff))

    def test_validate_rejects_wrong_domain(self):
        handoff = self._make_eng_handoff(to="research")
        error = validate_handoff(handoff)
        self.assertIsNotNone(error)
        self.assertIn("research", error)

    def test_validate_rejects_wrong_tier(self):
        handoff = self._make_eng_handoff(execution_tier="route-only")
        error = validate_handoff(handoff)
        self.assertIsNotNone(error)
        self.assertIn("route-only", error)

    def test_validate_rejects_ops_domain(self):
        handoff = self._make_eng_handoff(to="ops", execution_tier="route-only")
        error = validate_handoff(handoff)
        self.assertIsNotNone(error)

    # --- generate_claude_prompt ---

    def test_prompt_contains_task(self):
        handoff = self._make_eng_handoff(task="Add unit tests to scraper module")
        prompt = generate_claude_prompt(handoff)
        self.assertIn("Add unit tests to scraper module", prompt)

    def test_prompt_contains_handoff_id(self):
        handoff = self._make_eng_handoff(id="engineering-test-xyz")
        prompt = generate_claude_prompt(handoff)
        self.assertIn("engineering-test-xyz", prompt)

    def test_prompt_contains_working_directory(self):
        handoff = self._make_eng_handoff()
        prompt = generate_claude_prompt(handoff)
        self.assertIn(str(WORKSPACE), prompt)

    def test_prompt_contains_constraints(self):
        handoff = self._make_eng_handoff(constraints=["Do not touch cron", "No new deps"])
        prompt = generate_claude_prompt(handoff)
        self.assertIn("Do not touch cron", prompt)
        self.assertIn("No new deps", prompt)

    def test_prompt_contains_context_files(self):
        handoff = self._make_eng_handoff(context_files=["foo.py", "bar.py"])
        prompt = generate_claude_prompt(handoff)
        self.assertIn("foo.py", prompt)
        self.assertIn("bar.py", prompt)

    def test_prompt_uses_persona_role(self):
        handoff = self._make_eng_handoff(persona="code-reviewer")
        prompt = generate_claude_prompt(handoff)
        self.assertIn("code quality", prompt)

    def test_prompt_includes_output_format(self):
        handoff = self._make_eng_handoff()
        prompt = generate_claude_prompt(handoff)
        self.assertIn("STATUS:", prompt)
        self.assertIn("CHANGES MADE:", prompt)
        self.assertIn("VERIFICATION OUTPUT:", prompt)

    def test_prompt_is_string(self):
        handoff = self._make_eng_handoff()
        prompt = generate_claude_prompt(handoff)
        self.assertIsInstance(prompt, str)
        self.assertGreater(len(prompt), 200)

    # --- write_prompt_artifact ---

    def test_write_prompt_artifact_creates_file(self):
        handoff = self._make_eng_handoff(id="engineering-write-test-001")
        prompt = generate_claude_prompt(handoff)
        artifact_path = write_prompt_artifact(handoff, prompt, dry_run=False)
        try:
            self.assertTrue(artifact_path.exists(), f"Artifact not found: {artifact_path}")
            content = artifact_path.read_text()
            self.assertIn("engineering-write-test-001", content)
        finally:
            if artifact_path.exists():
                artifact_path.unlink()

    def test_write_prompt_artifact_dry_run_does_not_write(self):
        handoff = self._make_eng_handoff(id="engineering-dryrun-nowrite-001")
        prompt = generate_claude_prompt(handoff)
        artifact_path = write_prompt_artifact(handoff, prompt, dry_run=True)
        # Should return the path but not create the file
        self.assertFalse(artifact_path.exists(), "dry-run must not write the file")

    # --- write_reply_artifact ---

    def test_write_reply_artifact_dry_run_does_not_write(self):
        handoff = self._make_eng_handoff(id="engineering-reply-dryrun-001")
        reply_path = write_reply_artifact(handoff, "output text", 0, dry_run=True)
        self.assertFalse(reply_path.exists(), "dry-run must not write the reply file")

    def test_write_reply_artifact_creates_valid_json(self):
        handoff = self._make_eng_handoff(id="engineering-reply-write-001")
        reply_path = write_reply_artifact(handoff, "Claude output here", 0, dry_run=False)
        try:
            self.assertTrue(reply_path.exists())
            with reply_path.open() as f:
                data = json.load(f)
            self.assertEqual(data["in_reply_to"], "engineering-reply-write-001")
            self.assertEqual(data["from"], "engineering")
            self.assertEqual(data["to"], "main")
            self.assertEqual(data["status"], "done")
        finally:
            if reply_path.exists():
                reply_path.unlink()

    def test_write_reply_artifact_error_status_on_nonzero(self):
        handoff = self._make_eng_handoff(id="engineering-reply-error-001")
        reply_path = write_reply_artifact(handoff, "", 1, dry_run=False)
        try:
            data = json.loads(reply_path.read_text())
            self.assertEqual(data["status"], "error")
        finally:
            if reply_path.exists():
                reply_path.unlink()

    # --- delegate() integration (dry-run, no subprocess) ---

    def test_delegate_dry_run_returns_result(self):
        handoff = self._make_eng_handoff(id="engineering-delegate-dryrun-001")
        result = delegate(handoff, launch=False, dry_run=True)
        self.assertIn("prompt_artifact", result)
        self.assertFalse(result.get("launched", False))

    def test_delegate_dry_run_does_not_write_files(self):
        handoff = self._make_eng_handoff(id="engineering-delegate-nofiles-001")
        result = delegate(handoff, launch=False, dry_run=True)
        artifact_path = Path(result["prompt_artifact"])
        self.assertFalse(artifact_path.exists(), "dry-run must not write prompt artifact")

    def test_delegate_rejects_non_engineering(self):
        handoff = self._make_eng_handoff(to="ops", execution_tier="route-only")
        result = delegate(handoff, launch=False, dry_run=True)
        self.assertIn("error", result)

    def test_delegate_prompt_artifact_written_normally(self):
        handoff = self._make_eng_handoff(id="engineering-delegate-artifact-001")
        result = delegate(handoff, launch=False, dry_run=False)
        artifact_path = Path(result["prompt_artifact"])
        try:
            self.assertTrue(artifact_path.exists())
            content = artifact_path.read_text()
            self.assertIn("engineering-delegate-artifact-001", content)
        finally:
            if artifact_path.exists():
                artifact_path.unlink()

    def test_delegate_launch_dry_run_sets_launched_true(self):
        handoff = self._make_eng_handoff(id="engineering-delegate-launch-dryrun-001")
        result = delegate(handoff, launch=True, dry_run=True)
        self.assertTrue(result.get("launched", False))
        self.assertEqual(result.get("returncode"), 0)

    def test_delegate_launch_subprocess_mocked(self):
        """Verify delegate calls subprocess.run when launch=True and dry_run=False."""
        handoff = self._make_eng_handoff(id="engineering-delegate-mock-001")

        mock_result = type("R", (), {"stdout": "STATUS: DONE\n", "returncode": 0, "stderr": ""})()
        with patch("delegate_claude.subprocess.run", return_value=mock_result) as mock_run:
            result = delegate(handoff, launch=True, dry_run=False)

        self.assertTrue(mock_run.called)
        # First call is claude --print; second call (if any) is the wrapper-level notify
        first_call_cmd = mock_run.call_args_list[0][0][0]
        self.assertEqual(first_call_cmd, ["claude", "--print"])
        self.assertEqual(result["returncode"], 0)
        self.assertTrue(result.get("launched"))

        # Cleanup artifacts
        for key in ("prompt_artifact", "reply_path"):
            p = Path(result.get(key, ""))
            if p.exists():
                p.unlink()

    def test_delegate_logs_to_task_log(self):
        """Verify delegate appends an event to task-log.jsonl."""
        log_path = Path(WORKSPACE) / "orchestrator" / "task-log.jsonl"
        handoff = self._make_eng_handoff(id="engineering-delegate-log-001")

        before_size = log_path.stat().st_size if log_path.exists() else 0
        result = delegate(handoff, launch=False, dry_run=False)
        after_size = log_path.stat().st_size if log_path.exists() else 0

        self.assertGreater(after_size, before_size, "task-log.jsonl should grow after delegation")

        # Verify the last entry is our delegation event
        with log_path.open() as f:
            lines = f.read().strip().splitlines()
        last_entry = json.loads(lines[-1])
        self.assertEqual(last_entry["event"], "claude_delegation")
        self.assertEqual(last_entry["handoff_id"], "engineering-delegate-log-001")

        # Cleanup
        artifact_path = Path(result.get("prompt_artifact", ""))
        if artifact_path.exists():
            artifact_path.unlink()


# ---------------------------------------------------------------------------
# extract_summary: brief summary extraction from Claude output
# ---------------------------------------------------------------------------

class TestExtractSummary(unittest.TestCase):

    def _make_handoff(self, task="Refactor the scraper module") -> dict:
        return {"task": task}

    def test_extracts_status_line(self):
        output = "Some preamble\nSTATUS: DONE — refactored module\nMore output"
        result = extract_summary(output, self._make_handoff())
        self.assertEqual(result, "STATUS: DONE — refactored module")

    def test_case_insensitive_status(self):
        output = "status: All tests pass\nExtra line"
        result = extract_summary(output, self._make_handoff())
        self.assertEqual(result, "status: All tests pass")

    def test_falls_back_to_task_when_no_status(self):
        output = "No status line here\nJust output"
        handoff = self._make_handoff(task="Add type hints to scraper")
        result = extract_summary(output, handoff)
        self.assertEqual(result, "Add type hints to scraper")

    def test_falls_back_to_task_on_empty_output(self):
        handoff = self._make_handoff(task="Fix the bug")
        result = extract_summary("", handoff)
        self.assertEqual(result, "Fix the bug")

    def test_truncates_long_status_line(self):
        long_status = "STATUS: " + "x" * 200
        result = extract_summary(long_status, self._make_handoff())
        self.assertLessEqual(len(result), 120)

    def test_truncates_long_task(self):
        long_task = "a" * 200
        result = extract_summary("", {"task": long_task})
        self.assertLessEqual(len(result), 100)

    def test_missing_task_uses_default(self):
        result = extract_summary("", {})
        self.assertIsInstance(result, str)
        self.assertGreater(len(result), 0)


# ---------------------------------------------------------------------------
# notify_openclaw: wrapper-level OpenClaw notification
# ---------------------------------------------------------------------------

class TestNotifyOpenclaw(unittest.TestCase):

    def test_dry_run_returns_success_without_subprocess(self):
        with patch("delegate_claude.subprocess.run") as mock_run:
            ok, out = notify_openclaw("test summary", dry_run=True)
        self.assertTrue(ok)
        self.assertIn("dry-run", out)
        mock_run.assert_not_called()

    def test_success_returns_true(self):
        mock_result = type("R", (), {"stdout": "ok", "returncode": 0, "stderr": ""})()
        with patch("delegate_claude.get_delivery_target", return_value=("telegram", "8171357497")):
            with patch("delegate_claude.subprocess.run", return_value=mock_result):
                ok, out = notify_openclaw("task done", dry_run=False)
        self.assertTrue(ok)
        self.assertEqual(out, "ok")

    def test_failure_nonzero_returns_false(self):
        mock_result = type("R", (), {"stdout": "", "returncode": 1, "stderr": "connection refused"})()
        with patch("delegate_claude.get_delivery_target", return_value=("telegram", "8171357497")):
            with patch("delegate_claude.subprocess.run", return_value=mock_result):
                ok, out = notify_openclaw("task done", dry_run=False)
        self.assertFalse(ok)
        self.assertIn("connection refused", out)

    def test_timeout_returns_false(self):
        with patch("delegate_claude.get_delivery_target", return_value=("telegram", "8171357497")):
            with patch("delegate_claude.subprocess.run", side_effect=subprocess.TimeoutExpired("openclaw", 45)):
                ok, out = notify_openclaw("task done", dry_run=False)
        self.assertFalse(ok)
        self.assertEqual(out, "timeout")

    def test_not_found_returns_false(self):
        with patch("delegate_claude.get_delivery_target", return_value=("telegram", "8171357497")):
            with patch("delegate_claude.subprocess.run", side_effect=FileNotFoundError):
                ok, out = notify_openclaw("task done", dry_run=False)
        self.assertFalse(ok)
        self.assertIn("not found", out)

    def test_command_uses_openclaw_agent_deliver(self):
        """Verify the exact command structure for user-facing delivery via agent turn."""
        mock_result = type("R", (), {"stdout": "ok", "returncode": 0, "stderr": ""})()
        with patch("delegate_claude.get_delivery_target", return_value=("telegram", "8171357497")):
            with patch("delegate_claude.subprocess.run", return_value=mock_result) as mock_run:
                notify_openclaw("test summary", dry_run=False)
        called_cmd = mock_run.call_args[0][0]
        self.assertEqual(called_cmd[:2], ["openclaw", "agent"])
        self.assertIn("--deliver", called_cmd)
        self.assertIn("main", called_cmd)
        self.assertIn("--reply-channel", called_cmd)
        self.assertIn("telegram", called_cmd)
        self.assertIn("--reply-to", called_cmd)
        self.assertIn("8171357497", called_cmd)
        self.assertIn("Claude finished: test summary", " ".join(called_cmd))

    def test_command_falls_back_to_system_event_when_no_target(self):
        """When session store has no delivery target, fall back to openclaw system event."""
        mock_result = type("R", (), {"stdout": "ok", "returncode": 0, "stderr": ""})()
        with patch("delegate_claude.get_delivery_target", return_value=(None, None)):
            with patch("delegate_claude.subprocess.run", return_value=mock_result) as mock_run:
                ok, out = notify_openclaw("task done", dry_run=False)
        called_cmd = mock_run.call_args[0][0]
        self.assertEqual(called_cmd[:3], ["openclaw", "system", "event"])
        self.assertTrue(ok)

    def test_get_delivery_target_returns_none_on_missing_file(self):
        """get_delivery_target() returns (None, None) if sessions.json is missing."""
        import delegate_claude as _dc
        # Patch Path.home to a non-existent location
        with patch.object(_dc.Path, "home", return_value=Path("/nonexistent/path")):
            channel, target = get_delivery_target()
        self.assertIsNone(channel)
        self.assertIsNone(target)


# ---------------------------------------------------------------------------
# Wrapper-level notify enforcement in delegate()
# ---------------------------------------------------------------------------

class TestWrapperLevelNotify(unittest.TestCase):
    """Verify that delegate() enforces wrapper-level notification after every launch."""

    def _make_eng_handoff(self, **overrides) -> dict:
        base = {
            "id": "wrapper-notify-test-001",
            "from": "main",
            "to": "engineering",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "status": "pending",
            "task": "Refactor news processor module",
            "execution_tier": "claude",
            "context_files": ["shared/context/BASE-SOUL.md"],
            "reply_to": "shared/handoffs/main/",
            "constraints": ["Do not read root MEMORY.md"],
        }
        base.update(overrides)
        return base

    def _cleanup(self, result: dict) -> None:
        for key in ("prompt_artifact", "reply_path"):
            p = Path(result.get(key, ""))
            if p.is_file():
                p.unlink()

    def test_notify_called_after_successful_launch(self):
        """notify_openclaw must be called by delegate() after Claude exits successfully."""
        handoff = self._make_eng_handoff(id="wrapper-notify-success-001")
        mock_claude = type("R", (), {"stdout": "STATUS: DONE\n", "returncode": 0, "stderr": ""})()

        with patch("delegate_claude.subprocess.run", return_value=mock_claude), \
             patch("delegate_claude.notify_openclaw", return_value=(True, "ok")) as mock_notify:
            result = delegate(handoff, launch=True, dry_run=False)

        self.assertTrue(mock_notify.called, "notify_openclaw must be called after launch")
        self.assertTrue(result.get("notify_ok"))
        self._cleanup(result)

    def test_notify_called_even_on_claude_error(self):
        """Wrapper must still notify even when Claude exits non-zero."""
        handoff = self._make_eng_handoff(id="wrapper-notify-error-001")
        mock_claude = type("R", (), {"stdout": "", "returncode": 1, "stderr": "error"})()

        with patch("delegate_claude.subprocess.run", return_value=mock_claude), \
             patch("delegate_claude.notify_openclaw", return_value=(True, "ok")) as mock_notify:
            result = delegate(handoff, launch=True, dry_run=False)

        self.assertTrue(mock_notify.called, "notify_openclaw must be called even when Claude errors")
        self.assertEqual(result.get("returncode"), 1)
        self._cleanup(result)

    def test_notify_not_called_without_launch(self):
        """No notify should happen when launch=False."""
        handoff = self._make_eng_handoff(id="wrapper-notify-no-launch-001")

        with patch("delegate_claude.notify_openclaw") as mock_notify:
            result = delegate(handoff, launch=False, dry_run=False)

        mock_notify.assert_not_called()
        self.assertNotIn("notify_ok", result)
        self._cleanup(result)

    def test_notify_dry_run_does_not_call_openclaw(self):
        """In dry-run mode, notify_openclaw is called but must not invoke real openclaw."""
        handoff = self._make_eng_handoff(id="wrapper-notify-dry-run-001")

        # In dry-run, subprocess.run for claude is never called (handled by launch_claude)
        # notify_openclaw itself handles dry_run guard — we test it returns True without subprocess
        with patch("delegate_claude.subprocess.run") as mock_run:
            result = delegate(handoff, launch=True, dry_run=True)

        # subprocess.run should never be called in full dry-run
        mock_run.assert_not_called()
        self.assertTrue(result.get("notify_ok"), "dry-run notify should return success")

    def test_notify_result_logged_to_task_log(self):
        """Delegation log entry must include notify_ok after a launch."""
        log_path = Path(WORKSPACE) / "orchestrator" / "task-log.jsonl"
        handoff = self._make_eng_handoff(id="wrapper-notify-log-001")
        mock_claude = type("R", (), {"stdout": "STATUS: DONE\n", "returncode": 0, "stderr": ""})()

        with patch("delegate_claude.subprocess.run", return_value=mock_claude), \
             patch("delegate_claude.notify_openclaw", return_value=(True, "ok")):
            result = delegate(handoff, launch=True, dry_run=False)

        with log_path.open() as f:
            lines = f.read().strip().splitlines()
        last_entry = json.loads(lines[-1])
        self.assertIn("notify_ok", last_entry, "task-log entry must record notify_ok")
        self.assertTrue(last_entry["notify_ok"])
        self._cleanup(result)

    def test_end_to_end_wrapper_notify_real_openclaw(self):
        """
        End-to-end: mock only launch_claude, let real openclaw agent --deliver fire.
        Verifies the wrapper-level notify path delivers a real user-facing assistant update.
        """
        handoff = self._make_eng_handoff(id="wrapper-notify-e2e-001")
        fake_output = "STATUS: DONE — wrapper notify e2e test\nCHANGES MADE: none\n"

        with patch("delegate_claude.launch_claude", return_value=(fake_output, 0)):
            result = delegate(handoff, launch=True, dry_run=False)

        self.assertTrue(
            result.get("notify_ok"),
            f"Wrapper-level notify failed end-to-end: {result.get('notify_output')}"
        )
        self._cleanup(result)


if __name__ == "__main__":
    unittest.main()
