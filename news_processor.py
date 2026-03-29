import sqlite3
import re
import hashlib
from datetime import datetime, timedelta
import os
import sys
import html as html_lib
from collections import Counter

# ---------------------------------------------------------------------------
# Topic definitions: tiered keyword scoring.
# tier1 = highly distinctive terms (score 3 each)
# tier2 = supporting/contextual terms  (score 1 each)
# Multi-word phrases are matched as substrings and via bigram comparison.
# ---------------------------------------------------------------------------
TOPIC_DEFINITIONS = {
    'iran-conflict': {
        'tier1': ['houthi', 'irgc', 'hormuz', 'tehran', 'hezbollah'],
        'tier2': ['iran', 'israel', 'gulf', 'red sea', 'uae', 'bahrain', 'lebanon', 'syria', 'missile', 'war'],
    },
    'us-politics': {
        'tier1': ['trump', 'vance', 'cpac', 'white house', 'oval office', 'maga'],
        'tier2': ['congress', 'lawmakers', 'president', 'senate', 'republican', 'democrat', 'washington', 'us government'],
    },
    'south-asia': {
        'tier1': ['india', 'pakistan', 'kashmir', 'modi', 'bangladesh'],
        'tier2': ['nepal', 'delhi', 'islamabad', 'karachi', 'mumbai', 'south asia'],
    },
    'ukraine-russia': {
        'tier1': ['ukraine', 'russia', 'zelenskyy', 'zelensky', 'putin', 'kyiv'],
        'tier2': ['nato', 'ceasefire', 'invasion', 'crimea', 'donbas', 'moscow', 'war'],
    },
    'business-tech': {
        'tier1': ['artificial intelligence', 'openai', 'tesla', 'nvidia'],
        'tier2': ['technology', 'ai', 'business', 'economy', 'shipping', 'market', 'stock', 'trade', 'elon', 'tariff', 'tariffs'],
    },
    'climate': {
        'tier1': ['climate change', 'global warming', 'greenhouse'],
        'tier2': ['climate', 'environment', 'emissions', 'renewable', 'fossil fuel', 'temperature'],
    },
}

# Backward-compat flat keyword list per topic (used by external callers)
TOPIC_KEYWORDS = {t: d['tier1'] + d['tier2'] for t, d in TOPIC_DEFINITIONS.items()}

STOPWORDS = {
    'the', 'a', 'an', 'and', 'or', 'to', 'of', 'in', 'on', 'for', 'with',
    'as', 'at', 'from', 'by', 'is', 'are', 'be', 'it', 'its', 'into',
    'over', 'after', 'this', 'that', 'their', 'his', 'her', 'our', 'your',
    'about', 'says', 'say', 'said', 'will', 'would', 'could', 'should',
    'also', 'new', 'has', 'have', 'had', 'was', 'were', 'been', 'can',
    'may', 'one', 'two', 'three', 'more', 'than', 'now', 'but', 'not',
    'all', 'what', 'who', 'how', 'when', 'where', 'which',
}

# Jaccard similarity threshold for considering two headlines near-duplicates
DEDUP_SIMILARITY_THRESHOLD = 0.50


# ---------------------------------------------------------------------------
# HTML cleaning (unchanged)
# ---------------------------------------------------------------------------

def clean_html_content(html_content):
    html_content = re.sub(r'^SECURITY NOTICE:.*?>>>\n', '', html_content, flags=re.DOTALL)
    html_content = re.sub(r'^Source: Web Fetch.*?---\n', '', html_content, flags=re.DOTALL)
    html_content = re.sub(r'<<<END_EXTERNAL_UNTRUSTED_CONTENT.*?>>>', '', html_content, flags=re.DOTALL)

    title_match = re.search(r"<title[^>]*>(.*?)</title>", html_content, re.IGNORECASE | re.DOTALL)
    description_match = re.search(r"<meta[^>]*name=['\"]description['\"][^>]*content=['\"](.*?)['\"][^>]*>", html_content, re.IGNORECASE | re.DOTALL)
    og_description_match = re.search(r"<meta[^>]*property=['\"]og:description['\"][^>]*content=['\"](.*?)['\"][^>]*>", html_content, re.IGNORECASE | re.DOTALL)

    clean_text = ""
    if title_match:
        clean_text += "Title: " + html_lib.unescape(title_match.group(1).strip()) + "\n"
    if og_description_match:
        clean_text += "Description: " + html_lib.unescape(og_description_match.group(1).strip()) + "\n"
    elif description_match:
        clean_text += "Description: " + html_lib.unescape(description_match.group(1).strip()) + "\n"

    if not clean_text or re.match(r'^\s*[:.#][^<>]*{', clean_text):
        text_only = re.sub(r'<script[^>]*>.*?<\/script>', '', html_content, flags=re.IGNORECASE | re.DOTALL)
        text_only = re.sub(r'<style[^>]*>.*?<\/style>', '', text_only, flags=re.IGNORECASE | re.DOTALL)
        text_only = re.sub(r'<!--.*?-->', '', text_only, flags=re.DOTALL)
        text_only = re.sub(r'<[^>]+>', '', text_only)
        text_only = html_lib.unescape(text_only)
        text_only = re.sub(r'\s+', ' ', text_only)
        clean_text = text_only.strip()
        if len(clean_text) > 500:
            clean_text = clean_text[:500] + "..."
        if not clean_text:
            clean_text = "Content extraction failed or page was empty/unparseable."
    return clean_text.strip()


# ---------------------------------------------------------------------------
# Headline utilities
# ---------------------------------------------------------------------------

def normalize_headline(text):
    text = html_lib.unescape(text)
    text = re.sub(r'<[^>]+>', ' ', text)
    text = re.sub(r'\\u[0-9a-fA-F]{4}', ' ', text)
    text = re.sub(r'\s+', ' ', text).strip(" -\u2013\u2014\n\t\r '\"")
    return text.strip()


def _headline_word_set(headline):
    """Return a frozenset of meaningful lowercase words for similarity checks."""
    words = re.findall(r"[a-zA-Z][a-zA-Z'-]+", headline.lower())
    return frozenset(w for w in words if w not in STOPWORDS and len(w) > 2)


def jaccard_similarity(set1, set2):
    """Jaccard similarity coefficient between two sets."""
    if not set1 or not set2:
        return 0.0
    intersection = len(set1 & set2)
    union = len(set1 | set2)
    return intersection / union if union else 0.0


def compute_headline_hash(headline):
    """MD5 of sorted normalized word set — stable fingerprint for exact dedup."""
    words = sorted(_headline_word_set(headline))
    return hashlib.md5(' '.join(words).encode('utf-8')).hexdigest()


# ---------------------------------------------------------------------------
# Topic inference: tiered scoring + bigram phrase matching
# ---------------------------------------------------------------------------

def infer_topic(headline):
    """
    Score each topic by matching tier1 (weight 3) and tier2 (weight 1) keywords.

    Single-word keywords are matched as whole words (avoids 'war' inside 'award').
    Multi-word phrases are matched as substrings of the lowercased headline.
    Returns the highest-scoring topic, or 'general' if nothing matches.
    """
    h = headline.lower()
    word_set = set(re.findall(r'\w+', h))

    scores = {}
    for topic, defn in TOPIC_DEFINITIONS.items():
        score = 0
        for kw in defn['tier1']:
            if ' ' in kw:       # multi-word phrase: substring match
                if kw in h:
                    score += 3
            else:               # single word: exact whole-word match
                if kw in word_set:
                    score += 3
        for kw in defn['tier2']:
            if ' ' in kw:
                if kw in h:
                    score += 1
            else:
                if kw in word_set:
                    score += 1
        scores[topic] = score

    best_topic, best_score = max(scores.items(), key=lambda kv: kv[1])
    return best_topic if best_score > 0 else 'general'


# ---------------------------------------------------------------------------
# Keyword extraction: unigrams + meaningful bigrams
# ---------------------------------------------------------------------------

def extract_keywords(headline):
    """Extract up to 8 meaningful unigrams and bigrams from a headline."""
    words = re.findall(r"[a-zA-Z][a-zA-Z'-]+", headline.lower())
    unigrams = [w for w in words if w not in STOPWORDS and len(w) > 2]
    bigrams = []
    for i in range(len(unigrams) - 1):
        bigrams.append(f"{unigrams[i]} {unigrams[i + 1]}")
    return (unigrams[:5] + bigrams[:3])[:8]


# ---------------------------------------------------------------------------
# Headline extraction from HTML
# ---------------------------------------------------------------------------

def extract_headlines(source_name, html_content):
    patterns = [
        r'<h1[^>]*>(.*?)</h1>',
        r'<h2[^>]*>(.*?)</h2>',
        r'<h3[^>]*>(.*?)</h3>',
        r'"headline"\s*:\s*"([^\"]{20,220})"',
    ]
    seen = set()
    items = []
    for pat in patterns:
        for match in re.findall(pat, html_content, re.IGNORECASE | re.DOTALL):
            headline = normalize_headline(match)
            if len(headline) < 25 or len(headline) > 220:
                continue
            lowered = headline.lower()
            if lowered in seen:
                continue
            bad_bits = [
                'cookie', 'feedback', 'settings placeholder', 'the bbc is in multiple languages',
                'read public/media/components', 'international desktop homepage', 'science & discovery',
                'celebrities & entertainment', 'space & exploration', 'health & wellness', 'climate & environment',
                'typeof(', 'null!=', 'subheader', 'header',
            ]
            if any(b in lowered for b in bad_bits):
                continue
            if not re.search(r'[a-z]{3,}', lowered):
                continue
            seen.add(lowered)
            topic = infer_topic(headline)
            keywords = ','.join(extract_keywords(headline)[:8])
            items.append((source_name, headline, topic, keywords))
    return items[:25]


# ---------------------------------------------------------------------------
# Database setup & schema migration
# ---------------------------------------------------------------------------

def setup_db():
    conn = sqlite3.connect('news.db')
    cursor = conn.cursor()
    cursor.execute(
        "CREATE TABLE IF NOT EXISTS news "
        "(id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT, content TEXT, "
        "timestamp DATETIME DEFAULT CURRENT_TIMESTAMP);"
    )
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS news_articles (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            source      TEXT,
            headline    TEXT,
            topic       TEXT,
            keywords    TEXT,
            timestamp   DATETIME DEFAULT CURRENT_TIMESTAMP,
            content_hash TEXT,
            cluster_id  INTEGER,
            is_duplicate INTEGER DEFAULT 0
        );
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS news_clusters (
            id                    INTEGER PRIMARY KEY AUTOINCREMENT,
            topic                 TEXT,
            representative_headline TEXT,
            source_count          INTEGER DEFAULT 1,
            sources               TEXT DEFAULT '',
            keywords              TEXT,
            first_seen            DATETIME DEFAULT CURRENT_TIMESTAMP,
            last_seen             DATETIME DEFAULT CURRENT_TIMESTAMP
        );
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_news_articles_timestamp ON news_articles(timestamp);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_news_articles_topic ON news_articles(topic);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_articles_hash ON news_articles(content_hash);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_articles_cluster ON news_articles(cluster_id);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_clusters_topic ON news_clusters(topic);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_clusters_last_seen ON news_clusters(last_seen);")
    conn.commit()
    conn.close()
    migrate_schema()


def migrate_schema():
    """Idempotently add new columns/tables to an existing DB without data loss."""
    conn = sqlite3.connect('news.db')
    cursor = conn.cursor()
    # Add new columns to news_articles if they don't exist yet
    for col, col_type in [
        ("content_hash", "TEXT"),
        ("cluster_id", "INTEGER"),
        ("is_duplicate", "INTEGER DEFAULT 0"),
    ]:
        try:
            cursor.execute(f"ALTER TABLE news_articles ADD COLUMN {col} {col_type}")
        except sqlite3.OperationalError:
            pass  # column already exists

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS news_clusters (
            id                    INTEGER PRIMARY KEY AUTOINCREMENT,
            topic                 TEXT,
            representative_headline TEXT,
            source_count          INTEGER DEFAULT 1,
            sources               TEXT DEFAULT '',
            keywords              TEXT,
            first_seen            DATETIME DEFAULT CURRENT_TIMESTAMP,
            last_seen             DATETIME DEFAULT CURRENT_TIMESTAMP
        );
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_articles_hash ON news_articles(content_hash);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_articles_cluster ON news_articles(cluster_id);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_clusters_topic ON news_clusters(topic);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_clusters_last_seen ON news_clusters(last_seen);")
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Deduplication & clustering helpers
# ---------------------------------------------------------------------------

def _find_or_create_cluster(cursor, headline, topic, keywords_str, timestamp, source):
    """
    Look for a recent cluster (last 48 h) whose representative headline has
    Jaccard similarity >= DEDUP_SIMILARITY_THRESHOLD with `headline`.

    - Match found  → update cluster (sources, source_count, last_seen)
                     return (cluster_id, is_duplicate=True)
    - No match     → insert new cluster
                     return (cluster_id, is_duplicate=False)
    """
    cutoff = (datetime.now() - timedelta(hours=48)).strftime('%Y-%m-%d %H:%M:%S')
    cursor.execute(
        "SELECT id, representative_headline, sources "
        "FROM news_clusters WHERE last_seen >= ? ORDER BY last_seen DESC LIMIT 300",
        (cutoff,),
    )
    recent_clusters = cursor.fetchall()

    headline_words = _headline_word_set(headline)
    best_cluster_id = None
    best_sim = 0.0
    best_sources_str = ''

    for cluster_id, rep_headline, sources_str in recent_clusters:
        rep_words = _headline_word_set(rep_headline)
        sim = jaccard_similarity(headline_words, rep_words)
        if sim > best_sim:
            best_sim = sim
            best_cluster_id = cluster_id
            best_sources_str = sources_str or ''

    if best_sim >= DEDUP_SIMILARITY_THRESHOLD and best_cluster_id is not None:
        existing_sources = set(s for s in best_sources_str.split(',') if s)
        existing_sources.add(source)
        cursor.execute(
            "UPDATE news_clusters SET last_seen = ?, source_count = ?, sources = ? WHERE id = ?",
            (timestamp, len(existing_sources), ','.join(sorted(existing_sources)), best_cluster_id),
        )
        return best_cluster_id, True
    else:
        cursor.execute(
            "INSERT INTO news_clusters "
            "(topic, representative_headline, source_count, sources, keywords, first_seen, last_seen) "
            "VALUES (?, ?, 1, ?, ?, ?, ?)",
            (topic, headline, source, keywords_str, timestamp, timestamp),
        )
        return cursor.lastrowid, False


# ---------------------------------------------------------------------------
# DB write helpers
# ---------------------------------------------------------------------------

def insert_news_entry(source, content, timestamp, raw_html=None):
    conn = sqlite3.connect('news.db')
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO news (source, content, timestamp) VALUES (?, ?, ?);",
        (source, content, timestamp),
    )
    if raw_html:
        recent_cutoff = (datetime.now() - timedelta(hours=24)).strftime('%Y-%m-%d %H:%M:%S')
        for s, headline, topic, keywords in extract_headlines(source, raw_html):
            content_hash = compute_headline_hash(headline)

            # Skip exact duplicate (same normalized content) from same source within 24 h
            cursor.execute(
                "SELECT id FROM news_articles "
                "WHERE content_hash = ? AND source = ? AND timestamp >= ?",
                (content_hash, s, recent_cutoff),
            )
            if cursor.fetchone():
                continue

            cluster_id, is_dup = _find_or_create_cluster(
                cursor, headline, topic, keywords, timestamp, s
            )

            cursor.execute(
                "INSERT INTO news_articles "
                "(source, headline, topic, keywords, timestamp, content_hash, cluster_id, is_duplicate) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?);",
                (s, headline, topic, keywords, timestamp, content_hash, cluster_id, 1 if is_dup else 0),
            )
    conn.commit()
    conn.close()


def prune_old_news():
    conn = sqlite3.connect('news.db')
    cursor = conn.cursor()
    one_week_ago = datetime.now() - timedelta(weeks=1)
    cutoff = one_week_ago.strftime('%Y-%m-%d %H:%M:%S')

    cursor.execute("SELECT id, source, content, timestamp FROM news WHERE timestamp < ?", (cutoff,))
    old_news_entries = cursor.fetchall()
    cursor.execute("DELETE FROM news_articles WHERE timestamp < ?", (cutoff,))
    cursor.execute("DELETE FROM news_clusters WHERE last_seen < ?", (cutoff,))

    if old_news_entries:
        os.makedirs('memory', exist_ok=True)
        archive_file = f"memory/{datetime.now().strftime('%Y-%m-%d')}.md"
        with open(archive_file, 'a') as f:
            f.write(
                "\n## News Insights (Archived - "
                + datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                + ")\n"
            )
            for news_id, source, content, timestamp_str in old_news_entries:
                f.write(f"- **Source:** {source}\n")
                f.write(f"  **Timestamp:** {timestamp_str}\n")
                f.write(f"  **Content Summary:** {content}\n\n")
                cursor.execute("DELETE FROM news WHERE id = ?", (news_id,))
        conn.commit()
        print(f"Archived {len(old_news_entries)} old news entries and deleted them from database.")
    else:
        print("No old news entries to archive or delete.")
    conn.close()


# ---------------------------------------------------------------------------
# Summarization: cluster-aware with cross-source confirmation
# ---------------------------------------------------------------------------

def summarize_topics(hours=72):
    """
    Return a list of topic summaries, each showing:
    - cluster count and cross-confirmed count (seen in 2+ sources)
    - top keywords aggregated from all article keywords in that topic
    - up to 5 cross-confirmed story clusters
    - up to 10 all clusters (most-confirmed first)
    """
    conn = sqlite3.connect('news.db')
    cur = conn.cursor()
    cutoff = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')

    # Clusters active within the window
    cur.execute(
        """
        SELECT nc.id, nc.topic, nc.representative_headline,
               nc.source_count, nc.sources, nc.keywords,
               COUNT(na.id) AS article_count
        FROM news_clusters nc
        LEFT JOIN news_articles na
               ON na.cluster_id = nc.id AND na.timestamp >= ?
        WHERE nc.last_seen >= ?
        GROUP BY nc.id
        ORDER BY nc.source_count DESC, article_count DESC
        """,
        (cutoff, cutoff),
    )
    clusters = cur.fetchall()

    # All articles in the window for keyword aggregation
    cur.execute(
        "SELECT topic, source, headline, keywords, timestamp "
        "FROM news_articles WHERE timestamp >= ? ORDER BY datetime(timestamp) DESC",
        (cutoff,),
    )
    all_articles = cur.fetchall()
    conn.close()

    # --- Build per-topic keyword counters ---
    topic_kw_counts = {}
    for topic, _src, _hl, keywords, _ts in all_articles:
        ctr = topic_kw_counts.setdefault(topic, Counter())
        for kw in (keywords.split(',') if keywords else []):
            kw = kw.strip()
            if kw:
                ctr[kw] += 1

    # --- Group clusters by topic ---
    by_topic = {}
    for cluster_id, topic, rep_headline, source_count, sources_str, keywords, article_count in clusters:
        sources_list = sorted(s for s in (sources_str or '').split(',') if s)
        by_topic.setdefault(topic, []).append({
            'id': cluster_id,
            'headline': rep_headline,
            'source_count': source_count,
            'sources': sources_list,
            'keywords': keywords or '',
            'article_count': article_count or 0,
        })

    summary = []
    for topic, cluster_list in sorted(
        by_topic.items(), key=lambda kv: len(kv[1]), reverse=True
    ):
        cross_confirmed = [c for c in cluster_list if c['source_count'] > 1]
        top_kws = [k for k, _ in topic_kw_counts.get(topic, Counter()).most_common(6)]
        summary.append({
            'topic': topic,
            'cluster_count': len(cluster_list),
            'cross_confirmed_count': len(cross_confirmed),
            'top_keywords': top_kws,
            'cross_confirmed_stories': cross_confirmed[:5],
            'all_clusters': cluster_list[:10],
        })
    return summary


def print_summary(hours=72):
    """Human-readable CLI output for the topics summary."""
    summary = summarize_topics(hours)
    if not summary:
        print(f"No clustered articles found in the last {hours} hours.")
        return
    print(f"\n=== News Cluster Summary (last {hours}h) ===\n")
    for block in summary:
        cross = block['cross_confirmed_count']
        total = block['cluster_count']
        kws = ', '.join(block['top_keywords']) or '(none)'
        print(f"[{block['topic'].upper()}]  {total} clusters, {cross} cross-confirmed")
        print(f"  Keywords: {kws}")
        if block['cross_confirmed_stories']:
            print("  Cross-confirmed stories:")
            for c in block['cross_confirmed_stories']:
                srcs = ', '.join(c['sources']) if c['sources'] else '?'
                print(f"    * {c['headline'][:100]}")
                print(f"      Sources: {srcs}  (seen {c['source_count']}x)")
        print()


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "insert":
        source_name = sys.argv[2]
        raw_html = sys.stdin.read()
        cleaned_content = clean_html_content(raw_html)
        current_timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        insert_news_entry(source_name, cleaned_content, current_timestamp, raw_html=raw_html)
        print(f"Processed and inserted news from {source_name}.")
    elif len(sys.argv) > 1 and sys.argv[1] == "prune":
        prune_old_news()
    elif len(sys.argv) > 1 and sys.argv[1] == "setup":
        setup_db()
    elif len(sys.argv) > 1 and sys.argv[1] == "topics":
        hours = int(sys.argv[2]) if len(sys.argv) > 2 else 72
        if "--raw" in sys.argv:
            for block in summarize_topics(hours):
                print(block)
        else:
            print_summary(hours)
    elif len(sys.argv) > 1 and sys.argv[1] == "migrate":
        migrate_schema()
        print("Schema migration complete.")
    else:
        print(
            "Usage: python news_processor.py "
            "insert <source_name> | prune | setup | migrate | topics [hours] [--raw]"
        )
