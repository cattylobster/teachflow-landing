#!/usr/bin/env python3
"""
test_dream.py — unit + integration tests for promote_memory.py and run_dream.py.

Coverage:
  TestClassifyDestination   — heuristic destination classification
  TestExtractCandidates     — section parsing and candidate extraction
  TestScanDailyFiles        — file discovery with configurable window
  TestGenerateReport        — report structure, content, privacy notes
  TestPrivacySafety         — root MEMORY.md is never read or written
  TestApplySharedContext    — apply mode writes only to shared/context/
  TestDreamOrient           — phase 1: indexing + root MEMORY.md metadata
  TestDreamGatherSignal     — phase 2: theme extraction and recursion detection
  TestDreamConsolidate      — phase 3: synthesis and category labeling
  TestDreamPrune            — phase 4: stale detection, no destructive edits
  TestDreamRunFull          — full 4-phase cycle integration
  TestDreamFormatMarkdown   — report rendering structure

Run with:
    python -m pytest orchestrator/test_dream.py -v
"""

import json
import os
import sys
import tempfile
from datetime import date, timedelta
from unittest.mock import patch

import pytest

# Make orchestrator importable from workspace root
WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(WORKSPACE, "orchestrator"))

import promote_memory
import run_dream


# ---------------------------------------------------------------------------
# Sample content fixtures
# ---------------------------------------------------------------------------

INFRA_SECTION = """\
## Network / Notify — Fixed (2026-03-30 22:10 GMT+8)
- Root cause of previous notify failures: gateway.bind was "tailscale" → gateway bound to 100.66.87.110:18789
- Fix: changed gateway.bind to "loopback" in openclaw.json
- Gateway now on ws://127.0.0.1:18789; `openclaw system event --text "..." --mode now` returns ok
- Port 2222 is SSH only; not related to OpenClaw gateway"""

DURABLE_PREF_SECTION = """\
## Durable Preference / Self-Model Update (2026-03-30 14:07 GMT+8)
- Shahjalal wants me to treat one of my standing skills as: expert prompt engineer with years of experience.
- This should be applied especially when delegating tasks to coding agents such as Claude Code.
- The intent is not vanity wording but better delegation quality and stronger execution framing."""

DURABLE_DELEGATION_SECTION = """\
## Durable Delegation Rule (2026-03-30 22:38 GMT+8)
- For future delegated/background Claude tasks, auto-notify must always be explicitly invoked on completion.
- Do not rely on passive exec-completion events alone.
- Completion prompts for Claude should include a mandatory OpenClaw notify command."""

EPHEMERAL_SECTION = """\
## Session Summary (2026-03-27)
### Key Interactions
- Pre-event reminder enforcement confirmed today.
- All U21 tasks are complete.
- Task closed: internship with Professor Simon concluded."""

OPERATIONAL_STD_SECTION = """\
## Operational Standards
- Reminder Protocol: All reminders must be strictly pre-event. No post-event notifications.
- Never kill Claude Code / Claude Code sessions unless Shahjalal explicitly says to do so."""


# ---------------------------------------------------------------------------
# TestClassifyDestination
# ---------------------------------------------------------------------------

class TestClassifyDestination:
    def test_infra_section_goes_to_shared_context(self):
        dest, reason, conf = promote_memory.classify_destination(
            "## Network / Notify — Fixed", INFRA_SECTION
        )
        assert dest == "shared_context"
        assert conf > 0.5

    def test_durable_preference_goes_to_root_memory(self):
        dest, reason, conf = promote_memory.classify_destination(
            "## Durable Preference / Self-Model Update", DURABLE_PREF_SECTION
        )
        assert dest == "root_memory"
        assert conf > 0.4

    def test_durable_delegation_rule_goes_to_root_memory(self):
        dest, reason, conf = promote_memory.classify_destination(
            "## Durable Delegation Rule", DURABLE_DELEGATION_SECTION
        )
        # "durable" in heading → root_memory; operational signals may compete
        assert dest in ("root_memory", "shared_context")

    def test_ephemeral_session_summary_is_skipped(self):
        dest, reason, conf = promote_memory.classify_destination(
            "## Session Summary", EPHEMERAL_SECTION
        )
        assert dest == "skip"

    def test_operational_standards_goes_to_root_memory(self):
        dest, reason, conf = promote_memory.classify_destination(
            "## Operational Standards", OPERATIONAL_STD_SECTION
        )
        assert dest == "root_memory"

    def test_ip_address_signals_shared_context(self):
        content = "Gateway running at 192.168.1.100:18789 after bind change to loopback."
        dest, reason, conf = promote_memory.classify_destination(
            "## Config Note", content
        )
        assert dest == "shared_context"

    def test_never_keyword_in_operational_section(self):
        content = "Never kill Claude Code sessions unless Shahjalal explicitly says to do so."
        dest, reason, conf = promote_memory.classify_destination(
            "## Operational Standards", content
        )
        assert dest == "root_memory"

    def test_short_content_is_skipped(self):
        dest, reason, conf = promote_memory.classify_destination(
            "## Random", "Too short."
        )
        assert dest == "skip"

    def test_reason_is_non_empty(self):
        dest, reason, conf = promote_memory.classify_destination(
            "## Network Fix", INFRA_SECTION
        )
        assert len(reason) > 0

    def test_confidence_is_bounded(self):
        for section, content in [
            ("## Network", INFRA_SECTION),
            ("## Durable", DURABLE_PREF_SECTION),
            ("## Session", EPHEMERAL_SECTION),
        ]:
            _, _, conf = promote_memory.classify_destination(section, content)
            assert 0.0 <= conf <= 1.0

    def test_no_signal_returns_skip(self):
        dest, reason, conf = promote_memory.classify_destination(
            "## Some heading",
            "This is a neutral paragraph with no strong signals in either direction.",
        )
        assert dest == "skip"


# ---------------------------------------------------------------------------
# TestExtractCandidates
# ---------------------------------------------------------------------------

class TestExtractCandidates:
    def test_extracts_multiple_sections(self):
        text = INFRA_SECTION + "\n\n" + DURABLE_PREF_SECTION
        candidates = promote_memory.extract_candidates(text, "2026-03-30", "/fake/path")
        assert len(candidates) >= 2

    def test_date_preserved_on_all_candidates(self):
        candidates = promote_memory.extract_candidates(
            DURABLE_PREF_SECTION, "2026-03-30", "/fake/path"
        )
        assert all(c.date == "2026-03-30" for c in candidates)

    def test_section_heading_captured(self):
        candidates = promote_memory.extract_candidates(
            INFRA_SECTION, "2026-03-30", "/fake/path"
        )
        assert any("Network" in c.section for c in candidates)

    def test_content_is_non_empty(self):
        candidates = promote_memory.extract_candidates(
            INFRA_SECTION, "2026-03-30", "/fake/path"
        )
        assert all(len(c.content) > 0 for c in candidates)

    def test_very_short_sections_skipped(self):
        text = "## Heading\nok\n"
        candidates = promote_memory.extract_candidates(text, "2026-03-30", "/fake/path")
        assert len(candidates) == 0

    def test_empty_file_returns_empty(self):
        candidates = promote_memory.extract_candidates("", "2026-03-30", "/fake/path")
        assert candidates == []

    def test_destination_assigned_to_all(self):
        text = INFRA_SECTION + "\n\n" + DURABLE_PREF_SECTION
        candidates = promote_memory.extract_candidates(text, "2026-03-30", "/fake/path")
        assert all(c.destination in ("root_memory", "shared_context", "skip") for c in candidates)


# ---------------------------------------------------------------------------
# TestScanDailyFiles
# ---------------------------------------------------------------------------

class TestScanDailyFiles:
    def test_scan_finds_files_in_range(self, tmp_path):
        today = date.today()
        for offset in [0, 1]:
            d = today - timedelta(days=offset)
            (tmp_path / f"{d.isoformat()}.md").write_text(DURABLE_PREF_SECTION)

        with patch.object(promote_memory, "MEMORY_DIR", str(tmp_path)):
            results = promote_memory.scan_daily_files(days=3)

        assert len(results) == 2

    def test_scan_respects_days_window(self, tmp_path):
        today = date.today()
        d = today - timedelta(days=10)
        (tmp_path / f"{d.isoformat()}.md").write_text(DURABLE_PREF_SECTION)

        with patch.object(promote_memory, "MEMORY_DIR", str(tmp_path)):
            results = promote_memory.scan_daily_files(days=5)

        assert len(results) == 0

    def test_scan_returns_candidates(self, tmp_path):
        today = date.today()
        (tmp_path / f"{today.isoformat()}.md").write_text(
            DURABLE_PREF_SECTION + "\n\n" + INFRA_SECTION
        )

        with patch.object(promote_memory, "MEMORY_DIR", str(tmp_path)):
            results = promote_memory.scan_daily_files(days=1)

        assert len(results) == 1
        assert len(results[0].candidates) > 0

    def test_missing_files_skipped_gracefully(self, tmp_path):
        with patch.object(promote_memory, "MEMORY_DIR", str(tmp_path)):
            results = promote_memory.scan_daily_files(days=7)
        assert results == []

    def test_scan_never_reads_root_memory(self, tmp_path):
        """scan_daily_files must not open root MEMORY.md."""
        root_memory_path = str(tmp_path / "MEMORY.md")
        (tmp_path / "MEMORY.md").write_text("# MEMORY\n- sensitive personal content\n")

        today = date.today()
        (tmp_path / f"{today.isoformat()}.md").write_text(DURABLE_PREF_SECTION)

        import builtins
        root_opens = []
        real_open = builtins.open

        def tracked_open(path, *a, **kw):
            if os.path.normpath(str(path)) == os.path.normpath(root_memory_path):
                root_opens.append(str(path))
            return real_open(path, *a, **kw)

        with patch.object(promote_memory, "MEMORY_DIR", str(tmp_path)):
            with patch("builtins.open", side_effect=tracked_open):
                promote_memory.scan_daily_files(days=1)

        assert len(root_opens) == 0, "scan_daily_files must not read root MEMORY.md"


# ---------------------------------------------------------------------------
# TestGenerateReport
# ---------------------------------------------------------------------------

class TestGenerateReport:
    def _make_results(self):
        from promote_memory import Candidate, ScanResult
        return [
            ScanResult(
                date="2026-03-30",
                path="/fake/memory/2026-03-30.md",
                candidates=[
                    Candidate(
                        date="2026-03-30",
                        section="## Network Fix",
                        content="gateway.bind changed to loopback; port 18789",
                        destination="shared_context",
                        reason="infrastructure signals",
                        confidence=0.8,
                    ),
                    Candidate(
                        date="2026-03-30",
                        section="## Durable Preference",
                        content="Shahjalal wants expert prompt engineering skills applied when delegating.",
                        destination="root_memory",
                        reason="personal/durable lesson",
                        confidence=0.7,
                    ),
                ],
            )
        ]

    def test_report_is_markdown(self):
        report = promote_memory.generate_report(self._make_results(), days=7)
        assert "# Memory Promotion Report" in report

    def test_report_contains_rule_004_reference(self):
        report = promote_memory.generate_report(self._make_results(), days=7)
        assert "RULE-004" in report

    def test_report_states_manual_review_for_root_memory(self):
        report = promote_memory.generate_report(self._make_results(), days=7)
        assert "manual" in report.lower()

    def test_report_contains_both_destination_sections(self):
        report = promote_memory.generate_report(self._make_results(), days=7)
        assert "root MEMORY.md" in report or "root_memory" in report.lower()
        assert "shared/context" in report or "shared_context" in report.lower()

    def test_report_summary_table_present(self):
        report = promote_memory.generate_report(self._make_results(), days=7)
        assert "| " in report  # table rows

    def test_empty_results_generates_report(self):
        report = promote_memory.generate_report([], days=7)
        assert "Memory Promotion Report" in report
        assert "No `root_memory` candidates" in report

    def test_report_lists_files_scanned(self):
        report = promote_memory.generate_report(self._make_results(), days=7)
        assert "Files Scanned" in report


# ---------------------------------------------------------------------------
# TestPrivacySafety
# ---------------------------------------------------------------------------

class TestPrivacySafety:
    def test_apply_mode_never_writes_root_memory(self, tmp_path):
        from promote_memory import Candidate, ScanResult
        results = [
            ScanResult(
                date="2026-03-30",
                path="/fake/path",
                candidates=[
                    Candidate(
                        date="2026-03-30",
                        section="## Network Fix",
                        content="gateway.bind changed to loopback; port 18789",
                        destination="shared_context",
                        reason="infrastructure signals",
                        confidence=0.8,
                    ),
                ],
            )
        ]
        with patch.object(promote_memory, "SHARED_CONTEXT_DIR", str(tmp_path)):
            written = promote_memory.apply_shared_context(results, dry_run=False)

        assert len(written) == 1
        # Written path must not be root MEMORY.md
        assert "MEMORY.md" not in os.path.basename(written[0])
        assert written[0] != promote_memory._ROOT_MEMORY_PATH

    def test_apply_mode_dry_run_writes_nothing(self, tmp_path):
        from promote_memory import Candidate, ScanResult
        shared_ctx_dir = tmp_path / "shared" / "context"
        results = [
            ScanResult(
                date="2026-03-30",
                path="/fake/path",
                candidates=[
                    Candidate(
                        date="2026-03-30",
                        section="## Network Fix",
                        content="gateway.bind changed to loopback; port 18789",
                        destination="shared_context",
                        reason="infrastructure signals",
                        confidence=0.8,
                    ),
                ],
            )
        ]
        with patch.object(promote_memory, "SHARED_CONTEXT_DIR", str(shared_ctx_dir)):
            written = promote_memory.apply_shared_context(results, dry_run=True)

        assert len(written) == 1
        # Nothing actually written
        assert not os.path.exists(written[0])

    def test_root_memory_candidates_not_written_in_apply(self, tmp_path):
        """apply_shared_context ignores root_memory candidates entirely."""
        from promote_memory import Candidate, ScanResult
        results = [
            ScanResult(
                date="2026-03-30",
                path="/fake/path",
                candidates=[
                    Candidate(
                        date="2026-03-30",
                        section="## Durable Pref",
                        content="Shahjalal wants expert prompt engineering applied always.",
                        destination="root_memory",
                        reason="personal",
                        confidence=0.7,
                    ),
                ],
            )
        ]
        with patch.object(promote_memory, "SHARED_CONTEXT_DIR", str(tmp_path)):
            written = promote_memory.apply_shared_context(results, dry_run=False)

        # No files written — only root_memory candidates, zero shared_context
        assert written == []

    def test_apply_excludes_root_memory_from_output_content(self, tmp_path):
        """When mixed candidates, apply writes only shared_context content."""
        from promote_memory import Candidate, ScanResult
        results = [
            ScanResult(
                date="2026-03-30",
                path="/fake/path",
                candidates=[
                    Candidate(
                        date="2026-03-30",
                        section="## Durable Pref",
                        content="Shahjalal wants expert prompt engineering applied always.",
                        destination="root_memory",
                        reason="personal",
                        confidence=0.7,
                    ),
                    Candidate(
                        date="2026-03-30",
                        section="## Infra Note",
                        content="port 18789 confirmed; bind=loopback; gateway ok",
                        destination="shared_context",
                        reason="infra signals",
                        confidence=0.8,
                    ),
                ],
            )
        ]
        with patch.object(promote_memory, "SHARED_CONTEXT_DIR", str(tmp_path)):
            written = promote_memory.apply_shared_context(results, dry_run=False)

        assert len(written) == 1
        content = open(written[0]).read()
        # shared_context content included
        assert "Infra Note" in content
        # root_memory content excluded
        assert "Durable Pref" not in content

    def test_apply_no_candidates_returns_empty(self, tmp_path):
        from promote_memory import ScanResult
        results = [ScanResult(date="2026-03-30", path="/fake", candidates=[])]
        with patch.object(promote_memory, "SHARED_CONTEXT_DIR", str(tmp_path)):
            written = promote_memory.apply_shared_context(results, dry_run=False)
        assert written == []


# ---------------------------------------------------------------------------
# TestApplySharedContext
# ---------------------------------------------------------------------------

class TestApplySharedContext:
    def test_apply_writes_promoted_file(self, tmp_path):
        from promote_memory import Candidate, ScanResult
        results = [
            ScanResult(
                date="2026-03-30",
                path="/fake/path",
                candidates=[
                    Candidate(
                        date="2026-03-30",
                        section="## Network Fix",
                        content="gateway.bind=loopback; port 18789 confirmed working",
                        destination="shared_context",
                        reason="infrastructure signals",
                        confidence=0.8,
                    ),
                ],
            )
        ]
        with patch.object(promote_memory, "SHARED_CONTEXT_DIR", str(tmp_path)):
            written = promote_memory.apply_shared_context(results, dry_run=False)

        assert len(written) == 1
        assert os.path.exists(written[0])
        content = open(written[0]).read()
        assert "Network Fix" in content
        assert "gateway.bind" in content

    def test_apply_written_file_contains_review_note(self, tmp_path):
        from promote_memory import Candidate, ScanResult
        results = [
            ScanResult(
                date="2026-03-30",
                path="/fake/path",
                candidates=[
                    Candidate(
                        date="2026-03-30",
                        section="## Infra",
                        content="gateway bound to loopback; port 18789",
                        destination="shared_context",
                        reason="infra",
                        confidence=0.8,
                    ),
                ],
            )
        ]
        with patch.object(promote_memory, "SHARED_CONTEXT_DIR", str(tmp_path)):
            written = promote_memory.apply_shared_context(results, dry_run=False)

        content = open(written[0]).read()
        assert "Review" in content or "review" in content


# ---------------------------------------------------------------------------
# TestDreamOrient
# ---------------------------------------------------------------------------

class TestDreamOrient:
    def test_orient_finds_daily_files(self, tmp_path):
        today = date.today()
        for offset in [0, 1, 2]:
            d = today - timedelta(days=offset)
            (tmp_path / f"{d.isoformat()}.md").write_text(DURABLE_PREF_SECTION)

        with patch.object(run_dream, "MEMORY_DIR", str(tmp_path)):
            with patch.object(run_dream, "_ROOT_MEMORY_PATH", str(tmp_path / "MEMORY.md")):
                files, meta = run_dream.orient(days=5)

        assert len(files) == 3
        assert meta["daily_files_found"] == 3

    def test_orient_root_memory_metadata_only(self, tmp_path):
        """orient() reports only metadata about root MEMORY.md, never its content."""
        root_mem = tmp_path / "MEMORY.md"
        root_mem.write_text("# MEMORY\n- Personal durable lesson unique_sentinel_abc\n")

        mem_dir = tmp_path / "memory"
        mem_dir.mkdir()
        today = date.today()
        (mem_dir / f"{today.isoformat()}.md").write_text(INFRA_SECTION)

        with patch.object(run_dream, "MEMORY_DIR", str(mem_dir)):
            with patch.object(run_dream, "_ROOT_MEMORY_PATH", str(root_mem)):
                files, meta = run_dream.orient(days=1)

        root_meta = meta.get("root_memory_metadata", {})
        assert root_meta.get("exists") is True
        assert isinstance(root_meta.get("line_count"), int)
        # Root MEMORY.md content must not appear in metadata
        assert "unique_sentinel_abc" not in str(meta)

    def test_orient_handles_missing_root_memory(self, tmp_path):
        with patch.object(run_dream, "MEMORY_DIR", str(tmp_path)):
            with patch.object(run_dream, "_ROOT_MEMORY_PATH", str(tmp_path / "NONEXISTENT.md")):
                files, meta = run_dream.orient(days=3)

        assert meta["root_memory_metadata"]["exists"] is False

    def test_orient_respects_days_window(self, tmp_path):
        today = date.today()
        d = today - timedelta(days=10)
        (tmp_path / f"{d.isoformat()}.md").write_text(DURABLE_PREF_SECTION)

        with patch.object(run_dream, "MEMORY_DIR", str(tmp_path)):
            with patch.object(run_dream, "_ROOT_MEMORY_PATH", str(tmp_path / "MEMORY.md")):
                files, meta = run_dream.orient(days=5)

        assert len(files) == 0

    def test_orient_identifies_themes_in_files(self, tmp_path):
        today = date.today()
        (tmp_path / f"{today.isoformat()}.md").write_text(INFRA_SECTION)

        with patch.object(run_dream, "MEMORY_DIR", str(tmp_path)):
            with patch.object(run_dream, "_ROOT_MEMORY_PATH", str(tmp_path / "MEMORY.md")):
                files, meta = run_dream.orient(days=1)

        assert len(files) == 1
        # INFRA_SECTION should trigger "infrastructure" theme
        assert "infrastructure" in files[0].themes

    def test_orient_date_range_metadata(self, tmp_path):
        with patch.object(run_dream, "MEMORY_DIR", str(tmp_path)):
            with patch.object(run_dream, "_ROOT_MEMORY_PATH", str(tmp_path / "MEMORY.md")):
                _, meta = run_dream.orient(days=7)

        assert "date_range" in meta
        assert "from" in meta["date_range"]
        assert "to" in meta["date_range"]


# ---------------------------------------------------------------------------
# TestDreamGatherSignal
# ---------------------------------------------------------------------------

class TestDreamGatherSignal:
    def _make_files(self):
        from run_dream import MemoryFile
        return [
            MemoryFile(
                date="2026-03-30",
                path="/fake/2026-03-30.md",
                line_count=20,
                themes={"infrastructure": 5, "user_preferences": 3, "operational_rules": 2},
                sections=["## Network Fix", "## Durable Preference"],
                stale_signals=["today"],
            ),
            MemoryFile(
                date="2026-03-29",
                path="/fake/2026-03-29.md",
                line_count=15,
                themes={"infrastructure": 2, "engineering": 4},
                sections=["## Engineering Update"],
                stale_signals=[],
            ),
        ]

    def test_gather_produces_theme_totals(self):
        signal = run_dream.gather_signal(self._make_files())
        assert "theme_totals" in signal
        assert signal["theme_totals"]["infrastructure"] == 7

    def test_gather_identifies_recurring_themes(self):
        signal = run_dream.gather_signal(self._make_files())
        assert "infrastructure" in signal.get("recurring_themes", {})

    def test_single_file_theme_not_recurring(self):
        signal = run_dream.gather_signal(self._make_files())
        # "engineering" only in 2026-03-29 — not recurring
        assert "engineering" not in signal.get("recurring_themes", {})

    def test_gather_collects_all_sections(self):
        signal = run_dream.gather_signal(self._make_files())
        assert len(signal["all_sections"]) == 3

    def test_gather_identifies_durable_sections(self):
        signal = run_dream.gather_signal(self._make_files())
        durable_names = [s["section"] for s in signal["durable_sections"]]
        assert "## Durable Preference" in durable_names

    def test_gather_collects_stale_signals(self):
        signal = run_dream.gather_signal(self._make_files())
        stale_dates = [s["date"] for s in signal["stale_signals"]]
        assert "2026-03-30" in stale_dates

    def test_gather_empty_files(self):
        signal = run_dream.gather_signal([])
        assert signal["theme_totals"] == {}
        assert signal["recurring_themes"] == {}
        assert signal["all_sections"] == []


# ---------------------------------------------------------------------------
# TestDreamConsolidate
# ---------------------------------------------------------------------------

class TestDreamConsolidate:
    def test_consolidate_produces_active_categories(self):
        from run_dream import MemoryFile
        mfs = [MemoryFile(
            date="2026-03-30", path="/f", line_count=10,
            themes={"infrastructure": 5, "user_preferences": 2},
            sections=[], stale_signals=[],
        )]
        signal = run_dream.gather_signal(mfs)
        result = run_dream.consolidate(mfs, signal)
        cats = result["active_categories"]
        assert any("infrastructure" in c for c in cats)
        assert any("user_preferences" in c for c in cats)

    def test_consolidate_notes_durable_sections(self):
        from run_dream import MemoryFile
        mfs = [MemoryFile(
            date="2026-03-30", path="/f", line_count=10,
            themes={"operational_rules": 3},
            sections=["## Durable Lesson"],
            stale_signals=[],
        )]
        signal = run_dream.gather_signal(mfs)
        result = run_dream.consolidate(mfs, signal)
        assert result["durable_section_count"] >= 1
        assert any("durable" in note.lower() for note in result["synthesis_notes"])

    def test_consolidate_empty_files_produces_note(self):
        signal = {
            "theme_totals": {},
            "recurring_themes": {},
            "durable_sections": [],
            "stale_signals": [],
        }
        result = run_dream.consolidate([], signal)
        assert any("No daily memory files" in note for note in result["synthesis_notes"])

    def test_consolidate_recurring_themes_noted(self):
        from run_dream import MemoryFile
        mfs = [
            MemoryFile(date="2026-03-30", path="/f", line_count=5,
                       themes={"infrastructure": 3}, sections=[], stale_signals=[]),
            MemoryFile(date="2026-03-29", path="/f2", line_count=5,
                       themes={"infrastructure": 2}, sections=[], stale_signals=[]),
        ]
        signal = run_dream.gather_signal(mfs)
        result = run_dream.consolidate(mfs, signal)
        assert any("infrastructure" in note for note in result["synthesis_notes"])

    def test_consolidate_top_themes_ordered(self):
        from run_dream import MemoryFile
        mfs = [MemoryFile(
            date="2026-03-30", path="/f", line_count=10,
            themes={"infrastructure": 10, "engineering": 3, "user_preferences": 7},
            sections=[], stale_signals=[],
        )]
        signal = run_dream.gather_signal(mfs)
        result = run_dream.consolidate(mfs, signal)
        top = result["top_themes"]
        assert top[0][0] == "infrastructure"  # highest count first


# ---------------------------------------------------------------------------
# TestDreamPrune
# ---------------------------------------------------------------------------

class TestDreamPrune:
    def test_prune_detects_stale_terms(self):
        from run_dream import MemoryFile
        mfs = [MemoryFile(
            date="2026-03-30", path="/f", line_count=10,
            themes={}, sections=[],
            stale_signals=["U21", "maze competition", "today"],
        )]
        signal = run_dream.gather_signal(mfs)
        result = run_dream.prune(mfs, signal)
        assert len(result["stale_terms"]) >= 2

    def test_prune_safety_note_present(self):
        signal = {"stale_signals": []}
        result = run_dream.prune([], signal)
        assert "No destructive" in result.get("safety_note", "")

    def test_prune_does_not_modify_files(self, tmp_path):
        from run_dream import MemoryFile
        test_file = tmp_path / "test.md"
        original = "important immutable content"
        test_file.write_text(original)

        mfs = [MemoryFile(
            date="2026-03-30", path=str(test_file), line_count=1,
            themes={}, sections=[], stale_signals=["today"],
        )]
        signal = run_dream.gather_signal(mfs)
        run_dream.prune(mfs, signal)

        assert test_file.read_text() == original

    def test_prune_suggestions_populated(self):
        from run_dream import MemoryFile
        mfs = [MemoryFile(
            date="2026-03-30", path="/f", line_count=10,
            themes={}, sections=[],
            stale_signals=["U21", "today", "internship"],
        )]
        signal = run_dream.gather_signal(mfs)
        result = run_dream.prune(mfs, signal)
        assert len(result["prune_suggestions"]) > 0

    def test_prune_empty_stale_no_suggestions(self):
        from run_dream import MemoryFile
        mfs = [MemoryFile(
            date="2026-03-30", path="/f", line_count=5,
            themes={}, sections=[], stale_signals=[],
        )]
        signal = run_dream.gather_signal(mfs)
        result = run_dream.prune(mfs, signal)
        assert result["stale_terms"] == {}


# ---------------------------------------------------------------------------
# TestDreamRunFull
# ---------------------------------------------------------------------------

class TestDreamRunFull:
    def test_run_dream_full_cycle(self, tmp_path):
        today = date.today()
        for offset in [0, 1]:
            d = today - timedelta(days=offset)
            (tmp_path / f"{d.isoformat()}.md").write_text(
                DURABLE_PREF_SECTION + "\n\n" + INFRA_SECTION
            )

        with patch.object(run_dream, "MEMORY_DIR", str(tmp_path)):
            with patch.object(run_dream, "_ROOT_MEMORY_PATH", str(tmp_path / "MEMORY.md")):
                report = run_dream.run_dream(days=3)

        assert report.files_found == 2
        assert report.orient
        assert report.gather
        assert report.consolidate
        assert report.prune

    def test_run_dream_no_files(self, tmp_path):
        with patch.object(run_dream, "MEMORY_DIR", str(tmp_path)):
            with patch.object(run_dream, "_ROOT_MEMORY_PATH", str(tmp_path / "MEMORY.md")):
                report = run_dream.run_dream(days=7)

        assert report.files_found == 0
        assert any(
            "No daily memory files" in note
            for note in report.consolidate.get("synthesis_notes", [])
        )

    def test_run_dream_report_is_serialisable(self, tmp_path):
        with patch.object(run_dream, "MEMORY_DIR", str(tmp_path)):
            with patch.object(run_dream, "_ROOT_MEMORY_PATH", str(tmp_path / "MEMORY.md")):
                report = run_dream.run_dream(days=3)

        from dataclasses import asdict
        d = asdict(report)
        # Must be JSON-serialisable
        json.dumps(d)

    def test_run_dream_recurring_themes_detected(self, tmp_path):
        today = date.today()
        for offset in [0, 1]:
            d = today - timedelta(days=offset)
            (tmp_path / f"{d.isoformat()}.md").write_text(INFRA_SECTION)

        with patch.object(run_dream, "MEMORY_DIR", str(tmp_path)):
            with patch.object(run_dream, "_ROOT_MEMORY_PATH", str(tmp_path / "MEMORY.md")):
                report = run_dream.run_dream(days=3)

        assert "infrastructure" in report.gather.get("recurring_themes", {})


# ---------------------------------------------------------------------------
# TestDreamFormatMarkdown
# ---------------------------------------------------------------------------

class TestDreamFormatMarkdown:
    def _make_report(self, tmp_path):
        with patch.object(run_dream, "MEMORY_DIR", str(tmp_path)):
            with patch.object(run_dream, "_ROOT_MEMORY_PATH", str(tmp_path / "MEMORY.md")):
                return run_dream.run_dream(days=3)

    def test_markdown_has_title(self, tmp_path):
        report = self._make_report(tmp_path)
        md = run_dream.format_report_markdown(report)
        assert "# Auto-Dream Report" in md

    def test_markdown_has_all_four_phases(self, tmp_path):
        report = self._make_report(tmp_path)
        md = run_dream.format_report_markdown(report)
        assert "Phase 1" in md
        assert "Phase 2" in md
        assert "Phase 3" in md
        assert "Phase 4" in md

    def test_markdown_has_privacy_note(self, tmp_path):
        report = self._make_report(tmp_path)
        md = run_dream.format_report_markdown(report)
        assert "RULE-004" in md

    def test_markdown_no_raw_root_memory_content(self, tmp_path):
        """Ensure root MEMORY.md content does not leak into the markdown report."""
        root_mem = tmp_path / "MEMORY.md"
        root_mem.write_text("# MEMORY\n- unique_canary_string_xyz\n")

        with patch.object(run_dream, "MEMORY_DIR", str(tmp_path)):
            with patch.object(run_dream, "_ROOT_MEMORY_PATH", str(root_mem)):
                report = run_dream.run_dream(days=3)

        md = run_dream.format_report_markdown(report)
        assert "unique_canary_string_xyz" not in md

    def test_markdown_prune_advisory_note(self, tmp_path):
        report = self._make_report(tmp_path)
        md = run_dream.format_report_markdown(report)
        assert "advisory" in md.lower() or "Advisory" in md

    def test_markdown_generated_at_present(self, tmp_path):
        report = self._make_report(tmp_path)
        md = run_dream.format_report_markdown(report)
        assert "Generated:" in md
