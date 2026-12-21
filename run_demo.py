#!/usr/bin/env python3
"""Run the ASEA mock demo: B3 with correct mock, B4 with broken-first mock."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from asea.llm import MockLLM
from asea.pipeline import run_pipeline
from asea.report import write_report

ISSUE = (
    "apply_discount returns the wrong price. A 10 percent discount on 200 "
    "should return 180, but the discount calculation subtracts the percent "
    "value directly from the price."
)


def main():
    root = Path(__file__).resolve().parent
    fixture = root / "demo-fixture"
    output = root / "demo-output"

    report_b3 = run_pipeline(fixture, ISSUE, "B3", MockLLM())
    paths_b3 = write_report(report_b3, output, "demo-b3")
    print(f"B3 status={report_b3['status']} attempts={len(report_b3['attempts'])} "
          f"report={paths_b3['markdown']}")

    report_b4 = run_pipeline(fixture, ISSUE, "B4", MockLLM(broken_first=True))
    paths_b4 = write_report(report_b4, output, "demo-b4")
    print(f"B4 status={report_b4['status']} attempts={len(report_b4['attempts'])} "
          f"report={paths_b4['markdown']}")

    if report_b3["status"] != "verified" or report_b4["status"] != "verified":
        raise SystemExit("demo failed: expected both runs verified")
    if len(report_b4["attempts"]) != 2:
        raise SystemExit("demo failed: B4 should succeed on the revision attempt")
    print("Demo OK: B3 verified in 1 attempt, B4 verified after 1 revision.")


if __name__ == "__main__":
    main()
