import sqlite3
import re
from datetime import datetime, timedelta
import os
import sys
import html as html_lib
from collections import Counter

TOPIC_KEYWORDS = {
    'iran-conflict': ['iran', 'israel', 'houthi', 'gulf', 'red sea', 'tehran', 'uae', 'bahrain', 'lebanon', 'syria', 'war', 'missile', 'irgc', 'hormuz'],
    'us-politics': ['trump', 'vance', 'cpac', 'congress', 'lawmakers', 'president', 'white house', 'us'],
    'south-asia': ['india', 'pakistan', 'nepal'],
    'ukraine-russia': ['ukraine', 'russia', 'zelenskyy'],
    'business-tech': ['technology', 'ai', 'artificial intelligence', 'business', 'economy', 'shipping'],
}

STOPWORDS = {
    'the','a','an','and','or','to','of','in','on','for','with','as','at','from','by','is','are','be','it','its','into','over','after','this','that','their','his','her','our','your','about'
}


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


def normalize_headline(text):
    text = html_lib.unescape(text)
    text = re.sub(r'<[^>]+>', ' ', text)
    text = re.sub(r'\\u[0-9a-fA-F]{4}', ' ', text)
    text = re.sub(r'\s+', ' ', text).strip(" -–—\n\t\r ' \"")
    return text.strip()


def infer_topic(headline):
    h = headline.lower()
    scores = {}
    for topic, keywords in TOPIC_KEYWORDS.items():
        scores[topic] = sum(1 for k in keywords if k in h)
    best_topic, best_score = max(scores.items(), key=lambda kv: kv[1])
    if best_score == 0:
        return 'general'
    return best_topic


def extract_keywords(headline):
    words = re.findall(r"[a-zA-Z][a-zA-Z'-]+", headline.lower())
    return [w for w in words if w not in STOPWORDS and len(w) > 2]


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
            # filter obvious junk/template strings
            bad_bits = [
                'cookie', 'feedback', 'settings placeholder', 'the bbc is in multiple languages',
                'read public/media/components', 'international desktop homepage', 'science & discovery',
                'celebrities & entertainment', 'space & exploration', 'health & wellness', 'climate & environment',
                'typeof(', 'null!=', 'subheader', 'header'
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


def setup_db():
    conn = sqlite3.connect('news.db')
    cursor = conn.cursor()
    cursor.execute("CREATE TABLE IF NOT EXISTS news (id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT, content TEXT, timestamp DATETIME DEFAULT CURRENT_TIMESTAMP);")
    cursor.execute("CREATE TABLE IF NOT EXISTS news_articles (id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT, headline TEXT, topic TEXT, keywords TEXT, timestamp DATETIME DEFAULT CURRENT_TIMESTAMP);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_news_articles_timestamp ON news_articles(timestamp);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_news_articles_topic ON news_articles(topic);")
    conn.commit()
    conn.close()


def insert_news_entry(source, content, timestamp, raw_html=None):
    conn = sqlite3.connect('news.db')
    cursor = conn.cursor()
    cursor.execute("INSERT INTO news (source, content, timestamp) VALUES (?, ?, ?);", (source, content, timestamp))
    if raw_html:
        for s, headline, topic, keywords in extract_headlines(source, raw_html):
            cursor.execute(
                "INSERT INTO news_articles (source, headline, topic, keywords, timestamp) VALUES (?, ?, ?, ?, ?);",
                (s, headline, topic, keywords, timestamp),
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

    if old_news_entries:
        os.makedirs('memory', exist_ok=True)
        with open('memory/2026-03-27.md', 'a') as f:
            f.write("\n## News Insights (Archived - " + datetime.now().strftime('%Y-%m-%d %H:%M:%S') + ")\n")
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


def summarize_topics(hours=72):
    conn = sqlite3.connect('news.db')
    cur = conn.cursor()
    cutoff = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
    cur.execute("SELECT topic, source, headline, keywords, timestamp FROM news_articles WHERE timestamp >= ? ORDER BY datetime(timestamp) DESC", (cutoff,))
    rows = cur.fetchall()
    conn.close()

    grouped = {}
    for topic, source, headline, keywords, timestamp in rows:
        grouped.setdefault(topic, []).append((source, headline, keywords, timestamp))

    summary = []
    for topic, items in sorted(grouped.items(), key=lambda kv: len(kv[1]), reverse=True):
        kw_counter = Counter()
        for _, _, keywords, _ in items:
            for kw in (keywords.split(',') if keywords else []):
                if kw:
                    kw_counter[kw] += 1
        summary.append({
            'topic': topic,
            'count': len(items),
            'top_keywords': [k for k, _ in kw_counter.most_common(6)],
            'headlines': items[:8],
        })
    return summary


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
        for block in summarize_topics(int(sys.argv[2]) if len(sys.argv) > 2 else 72):
            print(block)
    else:
        print("Usage: python news_processor.py insert <source_name> OR prune OR setup OR topics [hours]")
