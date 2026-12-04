"""Insert the latest evaluation summary into README.md, between the eval-results markers."""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
START, END = "<!-- eval-results:start -->", "<!-- eval-results:end -->"


def inject(readme: str, results_markdown: str) -> str:
    if START not in readme or END not in readme:
        raise ValueError(f"README.md needs the {START} / {END} markers")
    body = re.sub(r"^# .*\n+", "", results_markdown.strip() + "\n")      # drop the report's own H1
    body = re.sub(r"^(#{2,})", r"\1#", body, flags=re.MULTILINE)          # nest headings under the README section
    return re.sub(f"{re.escape(START)}.*?{re.escape(END)}", lambda _: f"{START}\n\n{body.strip()}\n\n{END}", readme, flags=re.DOTALL)


def main() -> int:
    results = ROOT / "evals" / "results" / "latest.md"
    if not results.exists():
        print("No evals/results/latest.md yet. Run `make eval` first.", file=sys.stderr)
        return 1
    readme = ROOT / "README.md"
    readme.write_text(inject(readme.read_text(encoding="utf-8"), results.read_text(encoding="utf-8")), encoding="utf-8")
    print("README.md results section updated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
