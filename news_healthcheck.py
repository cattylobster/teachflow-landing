import sqlite3
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

WORKDIR = Path('/home/shahjalal/.openclaw/workspace')
DB_PATH = WORKDIR / 'news.db'
TARGET = '8171357497'
MAX_AGE_HOURS = 12
MIN_EXPECTED_SOURCES = 3


def send_alert(message: str) -> None:
    subprocess.run(
        [
            'openclaw', 'message', 'send',
            '--channel=telegram',
            f'--target={TARGET}',
            f'--message={message}',
        ],
        check=False,
    )


def main() -> int:
    if not DB_PATH.exists():
        send_alert('News monitor alert: news.db is missing.')
        return 1

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    try:
        cur.execute('select source, max(timestamp) from news group by source')
        rows = cur.fetchall()
    except Exception as e:
        send_alert(f'News monitor alert: failed to query news.db ({e}).')
        return 1
    finally:
        conn.close()

    now = datetime.now()
    cutoff = now - timedelta(hours=MAX_AGE_HOURS)
    fresh = []
    stale = []

    for source, ts in rows:
        try:
            dt = datetime.strptime(ts, '%Y-%m-%d %H:%M:%S')
        except Exception:
            stale.append(f'{source}: bad timestamp {ts!r}')
            continue
        if dt >= cutoff:
            fresh.append(source)
        else:
            stale.append(f'{source}: last update {ts}')

    if len(fresh) < MIN_EXPECTED_SOURCES:
        details = '; '.join(stale) if stale else 'not enough fresh sources'
        send_alert(f'News monitor alert: ingestion is stale/broken. Fresh sources={len(fresh)}/{MIN_EXPECTED_SOURCES}. {details}')
        return 1

    print('OK', fresh)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
