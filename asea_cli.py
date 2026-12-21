#!/usr/bin/env python3
"""CLI end-to-end ASEA untuk repository lokal.

Default tanpa biaya: memakai MockLLM, tidak memanggil API apa pun, dan tidak
pernah mengubah repository asli. Patch hanya diterapkan ke repository asli
bila status verified dan flag --apply --i-approve diberikan eksplisit.

Contoh:
  python3 asea_cli.py demo-fixture --issue-file issue.txt --config B4 --static --dashboard
"""
from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from asea.dashboard import render_dashboard
from asea.llm import MockLLM
from asea.pipeline import run_pipeline
from asea.report import write_report
from asea.static_analysis import analyze_repository


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("repo", help="path repository lokal")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--issue", help="teks issue")
    group.add_argument("--issue-file", help="file berisi teks issue")
    p.add_argument("--config", default="B3", choices=["B0", "B1", "B2", "B3", "B4"])
    p.add_argument("--test-command", help="perintah test, contoh: 'python3 -m pytest -q'")
    p.add_argument("--token-budget", type=int, default=24000)
    p.add_argument("--test-timeout", type=int, default=120)
    p.add_argument("--out", default="asea-output", help="direktori output laporan")
    p.add_argument("--name", default="run", help="nama file laporan")
    p.add_argument("--broken-first", action="store_true",
                   help="mock menghasilkan patch salah dulu (khusus demo B4)")
    p.add_argument("--static", action="store_true", help="sertakan static analysis")
    p.add_argument("--db", help="simpan run ke SQLite database ini")
    p.add_argument("--dashboard", action="store_true", help="tulis dashboard.html")
    p.add_argument("--apply", action="store_true",
                   help="terapkan patch terverifikasi ke repository asli")
    p.add_argument("--i-approve", action="store_true",
                   help="persetujuan manusia eksplisit untuk --apply")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        print(f"repository tidak ditemukan: {repo}", file=sys.stderr)
        return 2
    if args.apply and not args.i_approve:
        print("--apply wajib disertai --i-approve sebagai persetujuan manusia.",
              file=sys.stderr)
        return 2
    issue = args.issue or Path(args.issue_file).read_text(encoding="utf-8")
    test_command = shlex.split(args.test_command) if args.test_command else None

    report = run_pipeline(repo, issue, args.config,
                          MockLLM(broken_first=args.broken_first),
                          test_command=test_command,
                          token_budget=args.token_budget,
                          test_timeout_s=args.test_timeout)
    out = Path(args.out)
    paths = write_report(report, out, args.name)

    findings = []
    if args.static:
        findings = analyze_repository(repo)['findings']
        (out / f"{args.name}-static.json").write_text(
            json.dumps(findings, indent=2), encoding="utf-8")
    if args.dashboard:
        (out / "dashboard.html").write_text(
            render_dashboard([report], None, findings), encoding="utf-8")

    if args.db:
        from asea.storage import connect, store_run
        rid = store_run(connect(args.db), report)
        print(f"tersimpan di {args.db} sebagai run {rid}")
    print(f"status={report['status']} config={report['config']} "
          f"attempts={len(report['attempts'])} laporan={paths['markdown']}")
    if findings:
        print(f"static findings (potential): {len(findings)}")
    if report["original_repo_hash_before"] != report["original_repo_hash_after"]:
        print("PERINGATAN: repository asli berubah selama run.", file=sys.stderr)
        return 1

    if args.apply:
        if report["status"] != "verified":
            print("patch tidak diterapkan: status bukan verified.", file=sys.stderr)
            return 1
        diff = report["attempts"][-1]["diff"]
        proc = subprocess.run(["git", "-C", str(repo), "apply", "-"],
                              input=diff, text=True, capture_output=True)
        if proc.returncode != 0:
            print(f"git apply gagal: {proc.stderr.strip()}", file=sys.stderr)
            return 1
        print("patch terverifikasi diterapkan ke repository asli atas persetujuan manusia.")
    return 0 if report["status"] == "verified" else 1


if __name__ == "__main__":
    raise SystemExit(main())
