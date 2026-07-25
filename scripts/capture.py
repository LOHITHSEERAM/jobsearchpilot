import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pilot.sources import browser

OUT = Path(__file__).resolve().parent.parent / "tests" / "fixtures"


def main():
    if len(sys.argv) < 3:
        print("usage: capture.py <name> <url> [profile]")
        return 1
    name, url = sys.argv[1], sys.argv[2]
    profile = sys.argv[3] if len(sys.argv) > 3 else None

    OUT.mkdir(parents=True, exist_ok=True)
    with browser.context(profile=profile) as page:
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        input("Scroll or log in if needed, then press Enter to capture... ")
        target = OUT / f"{name}.html"
        target.write_text(page.content(), encoding="utf-8")
        print(f"saved {target} ({target.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
