"""
Tests for news_processor.py — topic inference, exact dedup, near-duplicate
clustering, cross-confirmation, and summarize_topics output shape.
"""

import hashlib
import os
import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta

from news_processor import (
    DEDUP_SIMILARITY_THRESHOLD,
    _find_or_create_cluster,
    _headline_word_set,
    compute_headline_hash,
    extract_keywords,
    infer_topic,
    jaccard_similarity,
    normalize_headline,
    setup_db,
    summarize_topics,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_in_memory_db():
    """Return an open in-memory SQLite connection with the news schema."""
    conn = sqlite3.connect(":memory:")
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE news_articles (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            source      TEXT,
            headline    TEXT,
            topic       TEXT,
            keywords    TEXT,
            timestamp   DATETIME DEFAULT CURRENT_TIMESTAMP,
            content_hash TEXT,
            cluster_id  INTEGER,
            is_duplicate INTEGER DEFAULT 0
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE news_clusters (
            id                    INTEGER PRIMARY KEY AUTOINCREMENT,
            topic                 TEXT,
            representative_headline TEXT,
            source_count          INTEGER DEFAULT 1,
            sources               TEXT DEFAULT '',
            keywords              TEXT,
            first_seen            DATETIME DEFAULT CURRENT_TIMESTAMP,
            last_seen             DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.commit()
    return conn


def _ts(hours_ago=0):
    return (datetime.now() - timedelta(hours=hours_ago)).strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------------------
# 1. Topic inference
# ---------------------------------------------------------------------------

class TestInferTopic(unittest.TestCase):

    def test_ukraine_russia_tier1(self):
        self.assertEqual(infer_topic("Putin visits Kyiv amid ceasefire talks"), "ukraine-russia")

    def test_us_politics_tier1(self):
        self.assertEqual(infer_topic("Trump signs executive order at the White House"), "us-politics")

    def test_iran_conflict_tier1(self):
        self.assertEqual(infer_topic("Houthi forces attack ship in the Red Sea"), "iran-conflict")

    def test_south_asia_tier1(self):
        self.assertEqual(infer_topic("Modi announces new policy in Delhi"), "south-asia")

    def test_business_tech_tier1(self):
        self.assertEqual(infer_topic("OpenAI launches new model to compete with Tesla"), "business-tech")

    def test_climate_tier1(self):
        self.assertEqual(infer_topic("Scientists warn about climate change and greenhouse gases"), "climate")

    def test_general_no_match(self):
        self.assertEqual(infer_topic("Local bakery wins best pie award"), "general")

    def test_word_boundary_no_false_positive(self):
        # 'war' inside 'award' must NOT trigger ukraine-russia
        result = infer_topic("Bakery wins national award for rye bread")
        self.assertNotEqual(result, "ukraine-russia")

    def test_multiword_phrase_matched(self):
        # 'white house' is a tier1 phrase for us-politics
        self.assertEqual(infer_topic("New briefing from the white house today"), "us-politics")

    def test_highest_scoring_topic_wins(self):
        # Both iran and ukraine keywords but ukraine dominates
        headline = "Zelenskyy meets with Ukraine and Russia envoys at NATO summit"
        self.assertEqual(infer_topic(headline), "ukraine-russia")

    def test_case_insensitive(self):
        self.assertEqual(infer_topic("TRUMP SIGNS BILL IN CONGRESS"), "us-politics")


# ---------------------------------------------------------------------------
# 2. Exact dedup — compute_headline_hash
# ---------------------------------------------------------------------------

class TestExactDedup(unittest.TestCase):

    def test_identical_headlines_same_hash(self):
        h = "Ukraine and Russia hold peace talks in Geneva"
        self.assertEqual(compute_headline_hash(h), compute_headline_hash(h))

    def test_different_word_order_same_hash(self):
        h1 = "Russia Ukraine talks peace Geneva holds"
        h2 = "Geneva holds peace talks Ukraine Russia"
        self.assertEqual(compute_headline_hash(h1), compute_headline_hash(h2))

    def test_stopwords_ignored(self):
        # Only stopword differences — resulting word sets must be identical
        h1 = "The Ukraine and Russia for peace talks"
        h2 = "Ukraine Russia peace talks"
        self.assertEqual(compute_headline_hash(h1), compute_headline_hash(h2))

    def test_different_headlines_different_hash(self):
        h1 = "Trump signs new executive order"
        h2 = "Biden vetoes climate legislation"
        self.assertNotEqual(compute_headline_hash(h1), compute_headline_hash(h2))

    def test_hash_is_hex_string(self):
        result = compute_headline_hash("Any headline here")
        self.assertIsInstance(result, str)
        self.assertEqual(len(result), 32)  # MD5 hex digest length


# ---------------------------------------------------------------------------
# 3. Jaccard similarity
# ---------------------------------------------------------------------------

class TestJaccardSimilarity(unittest.TestCase):

    def test_identical_sets(self):
        s = frozenset(["ukraine", "russia", "peace"])
        self.assertAlmostEqual(jaccard_similarity(s, s), 1.0)

    def test_disjoint_sets(self):
        a = frozenset(["apple", "banana"])
        b = frozenset(["car", "train"])
        self.assertAlmostEqual(jaccard_similarity(a, b), 0.0)

    def test_partial_overlap(self):
        a = frozenset(["ukraine", "russia", "peace", "talks"])
        b = frozenset(["ukraine", "russia", "conflict", "war"])
        # intersection = {ukraine, russia}, union = {ukraine, russia, peace, talks, conflict, war}
        self.assertAlmostEqual(jaccard_similarity(a, b), 2 / 6)

    def test_empty_set_returns_zero(self):
        self.assertEqual(jaccard_similarity(frozenset(), frozenset(["word"])), 0.0)
        self.assertEqual(jaccard_similarity(frozenset(["word"]), frozenset()), 0.0)
        self.assertEqual(jaccard_similarity(frozenset(), frozenset()), 0.0)

    def test_above_threshold_for_near_duplicate(self):
        # These share 7/8 meaningful words — Jaccard = 0.875
        h1 = _headline_word_set("Russia launches drone strikes on Kyiv Ukraine eastern cities")
        h2 = _headline_word_set("Russia launches drone strikes on Kyiv and eastern Ukraine")
        sim = jaccard_similarity(h1, h2)
        self.assertGreaterEqual(sim, DEDUP_SIMILARITY_THRESHOLD)

    def test_below_threshold_for_different_stories(self):
        h1 = _headline_word_set("Trump signs new trade deal with Canada")
        h2 = _headline_word_set("Climate scientists warn of rising sea levels")
        sim = jaccard_similarity(h1, h2)
        self.assertLess(sim, DEDUP_SIMILARITY_THRESHOLD)


# ---------------------------------------------------------------------------
# 4. Near-duplicate clustering — _find_or_create_cluster
# ---------------------------------------------------------------------------

class TestFindOrCreateCluster(unittest.TestCase):

    def _run(self, conn, headline, topic="general", keywords="", source="src_a", ts=None):
        ts = ts or _ts()
        cur = conn.cursor()
        result = _find_or_create_cluster(cur, headline, topic, keywords, ts, source)
        conn.commit()
        return result

    def test_first_headline_creates_cluster(self):
        conn = _make_in_memory_db()
        cluster_id, is_dup = self._run(conn, "Ukraine signs ceasefire agreement with Russia")
        self.assertIsNotNone(cluster_id)
        self.assertFalse(is_dup)

    def test_near_duplicate_joins_existing_cluster(self):
        conn = _make_in_memory_db()
        # Jaccard 0.875 — well above the 0.5 threshold
        h1 = "Russia launches drone strikes on Kyiv Ukraine eastern cities"
        h2 = "Russia launches drone strikes on Kyiv and eastern Ukraine"
        id1, dup1 = self._run(conn, h1)
        id2, dup2 = self._run(conn, h2)
        self.assertFalse(dup1)
        self.assertTrue(dup2)
        self.assertEqual(id1, id2)

    def test_unrelated_headline_creates_new_cluster(self):
        conn = _make_in_memory_db()
        id1, _ = self._run(conn, "Trump wins re-election in landslide victory")
        id2, dup2 = self._run(conn, "Climate scientists warn of rising ocean temperatures")
        self.assertFalse(dup2)
        self.assertNotEqual(id1, id2)

    def test_old_cluster_not_matched(self):
        """A cluster older than 48 h should not match a new headline."""
        conn = _make_in_memory_db()
        old_ts = _ts(hours_ago=50)
        h = "Russia launches massive drone attack on Ukraine infrastructure"
        id1, _ = self._run(conn, h, ts=old_ts)
        # Now insert effectively the same headline at current time
        id2, dup2 = self._run(conn, h)
        self.assertFalse(dup2)
        self.assertNotEqual(id1, id2)

    def test_source_count_increments_on_near_dup(self):
        conn = _make_in_memory_db()
        h1 = "Russia launches drone strikes on Kyiv Ukraine eastern cities"
        h2 = "Russia launches drone strikes on Kyiv and eastern Ukraine"
        self._run(conn, h1, source="bbc")
        self._run(conn, h2, source="reuters")
        cur = conn.cursor()
        cur.execute("SELECT source_count FROM news_clusters")
        counts = [row[0] for row in cur.fetchall()]
        self.assertEqual(counts, [2])

    def test_same_source_deduped_in_sources_set(self):
        """Same source repeated must not inflate source_count."""
        conn = _make_in_memory_db()
        h1 = "Russia launches drone strikes on Kyiv Ukraine eastern cities"
        h2 = "Russia launches drone strikes on Kyiv and eastern Ukraine"
        self._run(conn, h1, source="bbc")
        self._run(conn, h2, source="bbc")  # same source
        cur = conn.cursor()
        cur.execute("SELECT source_count, sources FROM news_clusters")
        row = cur.fetchone()
        self.assertEqual(row[0], 1)
        self.assertEqual(row[1], "bbc")


# ---------------------------------------------------------------------------
# 5. Cross-confirmation / source_count via summarize_topics
# ---------------------------------------------------------------------------

class TestCrossConfirmation(unittest.TestCase):
    """
    Uses a real temp DB file to test insert_news_entry + summarize_topics
    end-to-end, including cross-source confirmation counting.
    """

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.orig_dir = os.getcwd()
        os.chdir(self.tmpdir)
        setup_db()
        # Populate the DB directly through _find_or_create_cluster
        self._conn = sqlite3.connect("news.db")
        self._cur = self._conn.cursor()

    def tearDown(self):
        self._conn.close()
        os.chdir(self.orig_dir)
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _insert_article(self, headline, topic, source, keywords="", ts=None):
        ts = ts or _ts()
        content_hash = compute_headline_hash(headline)
        cluster_id, is_dup = _find_or_create_cluster(
            self._cur, headline, topic, keywords, ts, source
        )
        self._cur.execute(
            "INSERT INTO news_articles "
            "(source, headline, topic, keywords, timestamp, content_hash, cluster_id, is_duplicate) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (source, headline, topic, keywords, ts, content_hash, cluster_id, 1 if is_dup else 0),
        )
        self._conn.commit()
        return cluster_id, is_dup

    def test_single_source_not_cross_confirmed(self):
        self._insert_article(
            "Putin signs deal", "ukraine-russia", "bbc", ts=_ts(1)
        )
        summary = summarize_topics(hours=72)
        topic_block = next(b for b in summary if b["topic"] == "ukraine-russia")
        self.assertEqual(topic_block["cross_confirmed_count"], 0)

    def test_two_sources_cross_confirmed(self):
        h1 = "Russia launches drone strikes on Kyiv Ukraine eastern cities"
        h2 = "Russia launches drone strikes on Kyiv and eastern Ukraine"
        self._insert_article(h1, "ukraine-russia", "bbc", ts=_ts(2))
        self._insert_article(h2, "ukraine-russia", "reuters", ts=_ts(1))
        summary = summarize_topics(hours=72)
        topic_block = next(b for b in summary if b["topic"] == "ukraine-russia")
        self.assertGreaterEqual(topic_block["cross_confirmed_count"], 1)

    def test_source_count_correct_in_cluster(self):
        h1 = "Russia launches drone strikes on Kyiv Ukraine eastern cities"
        h2 = "Russia launches drone strikes on Kyiv and eastern Ukraine"
        self._insert_article(h1, "ukraine-russia", "bbc", ts=_ts(2))
        self._insert_article(h2, "ukraine-russia", "reuters", ts=_ts(1))
        self._cur.execute("SELECT source_count FROM news_clusters")
        counts = [r[0] for r in self._cur.fetchall()]
        self.assertIn(2, counts)


# ---------------------------------------------------------------------------
# 6. summarize_topics output shape
# ---------------------------------------------------------------------------

class TestSummarizeTopicsShape(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.orig_dir = os.getcwd()
        os.chdir(self.tmpdir)
        setup_db()
        conn = sqlite3.connect("news.db")
        cur = conn.cursor()
        ts = _ts(1)
        for i, (headline, topic, source) in enumerate([
            ("Russia launches drone strikes on Kyiv Ukraine eastern cities", "ukraine-russia", "bbc"),
            ("Russia launches drone strikes on Kyiv and eastern Ukraine", "ukraine-russia", "reuters"),
            ("Trump signs executive order at the White House today", "us-politics", "cnn"),
            ("Modi announces major economic policy changes in Delhi", "south-asia", "aljazeera"),
        ]):
            content_hash = compute_headline_hash(headline)
            cluster_id, is_dup = _find_or_create_cluster(
                cur, headline, topic, "kw1,kw2", ts, source
            )
            cur.execute(
                "INSERT INTO news_articles "
                "(source, headline, topic, keywords, timestamp, content_hash, cluster_id, is_duplicate) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (source, headline, topic, "kw1,kw2", ts, content_hash, cluster_id, 1 if is_dup else 0),
            )
        conn.commit()
        conn.close()

    def tearDown(self):
        os.chdir(self.orig_dir)
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_returns_list(self):
        result = summarize_topics(hours=72)
        self.assertIsInstance(result, list)

    def test_each_block_has_required_keys(self):
        result = summarize_topics(hours=72)
        required = {
            "topic", "cluster_count", "cross_confirmed_count",
            "top_keywords", "cross_confirmed_stories", "all_clusters",
        }
        for block in result:
            self.assertTrue(required.issubset(block.keys()), f"Missing keys in block: {block}")

    def test_cluster_count_positive(self):
        result = summarize_topics(hours=72)
        for block in result:
            self.assertGreater(block["cluster_count"], 0)

    def test_cross_confirmed_stories_is_list(self):
        result = summarize_topics(hours=72)
        for block in result:
            self.assertIsInstance(block["cross_confirmed_stories"], list)

    def test_all_clusters_is_list(self):
        result = summarize_topics(hours=72)
        for block in result:
            self.assertIsInstance(block["all_clusters"], list)

    def test_cross_confirmed_count_lte_cluster_count(self):
        result = summarize_topics(hours=72)
        for block in result:
            self.assertLessEqual(
                block["cross_confirmed_count"], block["cluster_count"]
            )

    def test_cross_confirmed_stories_have_source_count_gt1(self):
        result = summarize_topics(hours=72)
        for block in result:
            for story in block["cross_confirmed_stories"]:
                self.assertGreater(story["source_count"], 1)

    def test_ukraine_russia_cross_confirmed(self):
        """The two near-duplicate Ukraine headlines from different sources must cross-confirm."""
        result = summarize_topics(hours=72)
        topic_block = next((b for b in result if b["topic"] == "ukraine-russia"), None)
        self.assertIsNotNone(topic_block)
        self.assertGreaterEqual(topic_block["cross_confirmed_count"], 1)

    def test_all_clusters_max_10(self):
        result = summarize_topics(hours=72)
        for block in result:
            self.assertLessEqual(len(block["all_clusters"]), 10)

    def test_cross_confirmed_stories_max_5(self):
        result = summarize_topics(hours=72)
        for block in result:
            self.assertLessEqual(len(block["cross_confirmed_stories"]), 5)

    def test_empty_db_returns_empty_list(self):
        # Point to a fresh empty DB
        tmpdir2 = tempfile.mkdtemp()
        orig = os.getcwd()
        try:
            os.chdir(tmpdir2)
            setup_db()
            result = summarize_topics(hours=72)
            self.assertEqual(result, [])
        finally:
            os.chdir(orig)
            shutil.rmtree(tmpdir2, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
