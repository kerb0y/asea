#!/usr/bin/env python3
"""Mock B0 to B4 experiment on the demo fixture. No paid API.

This validates the experiment runner, record schema, summaries, paired
statistics, and report generator. One fixture instance cannot support any
scientific claim, and the report says so through its sample size.
"""
from pathlib import Path

from asea.experiment import record_from_pipeline, write_report
from asea.llm import MockLLM
from asea.pipeline import run_pipeline

ROOT = Path(__file__).resolve().parent
ISSUE = ("apply_discount returns the wrong value. A 10 percent discount on "
         "200 should return 180, but it returns 190.")


def main():
    records = []
    for config in ["B0", "B1", "B2", "B3", "B4"]:
        llm = MockLLM(broken_first=(config == "B4"))
        report = run_pipeline(ROOT / "demo-fixture", ISSUE, config, llm)
        gold_file = "pricing/core.py"
        ranked_files = [entry["file"] for entry in report["ranked_files"]]
        file_rr = 0.0
        if gold_file in ranked_files:
            file_rr = 1.0 / (ranked_files.index(gold_file) + 1)
        symbol_rr = 0.0
        for position, entry in enumerate(report["ranked_symbols"], start=1):
            if entry["file"] == gold_file and entry["name"] == "apply_discount":
                symbol_rr = 1.0 / position
                break
        records.append(record_from_pipeline(
            "demo-fixture-discount", report,
            grading={"localization_file_rr": file_rr,
                     "localization_symbol_rr": symbol_rr},
            price_per_million_input=2.0, price_per_million_output=10.0))
        print(config, report["status"], "attempts", len(report["attempts"]))
    write_report(records, ROOT / "demo-output" / "mock-experiment",
                 title="ASEA mock experiment, demo fixture only")
    print("wrote demo-output/mock-experiment/EXPERIMENT_REPORT.md")


if __name__ == "__main__":
    main()
