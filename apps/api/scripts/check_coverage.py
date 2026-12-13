"""Verify SPEC.md §17 coverage thresholds from pytest's coverage.json output."""

from __future__ import annotations

import json
from pathlib import Path


def main() -> int:
    cov_path = Path("coverage.json")
    if not cov_path.exists():
        print("Missing coverage.json — run pytest --cov-report=json:coverage.json first")
        return 1

    data = json.loads(cov_path.read_text(encoding="utf-8"))
    overall = float(data["totals"]["percent_covered"])
    files: dict[str, dict[str, object]] = data["files"]

    sec_summaries = [
        v["summary"]
        for k, v in files.items()
        if k.replace("\\", "/").startswith("app/security/")
    ]
    sec_covered = sum(int(s["covered_lines"]) for s in sec_summaries)  # type: ignore[index]
    sec_total = sum(int(s["num_statements"]) for s in sec_summaries)  # type: ignore[index]
    sec_pct = (100.0 * sec_covered / sec_total) if sec_total else 0.0

    parser_key = next(k for k in files if k.replace("\\", "/").endswith("app/hw/parsers.py"))
    parser_pct = float(files[parser_key]["summary"]["percent_covered"])  # type: ignore[index]

    print(
        f"COVERAGE_GATE -> overall={overall:.2f}% (>=75%), "
        f"security={sec_pct:.2f}% (>=90%), parsers={parser_pct:.2f}% (>=90%)"
    )
    if overall < 75.0 or sec_pct < 90.0 or parser_pct < 90.0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
