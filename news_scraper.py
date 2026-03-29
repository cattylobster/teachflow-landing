import subprocess
import sys
import urllib.request

SOURCES = {
    "BBC": "https://www.bbc.com/news",
    "AlJazeera": "https://www.aljazeera.com",
    "CNN": "https://edition.cnn.com",
}

USER_AGENT = "Mozilla/5.0 (X11; Linux arm64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123 Safari/537.36"


def fetch_source(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def main() -> int:
    subprocess.run([sys.executable, "news_processor.py", "setup"], check=True)

    failures = []
    for source_name, url in SOURCES.items():
        try:
            fetched = fetch_source(url)
            subprocess.run(
                [sys.executable, "news_processor.py", "insert", source_name],
                input=fetched,
                text=True,
                check=True,
            )
            print(f"Inserted latest content for {source_name}")
        except Exception as e:
            failures.append((source_name, str(e)))
            print(f"ERROR: failed for {source_name}: {e}")

    subprocess.run([sys.executable, "news_processor.py", "prune"], check=True)

    if failures:
        print("Some sources failed:")
        for source, err in failures:
            print(f"- {source}: {err}")
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
