"""Manual patch audit tools.

All resolved patches are audited after deduplication by instance and
normalized diff. Labels are correct, plausible_overfitting, incorrect, or
uncertain. Uncertain stays uncertain. A second reviewer enables Cohen kappa.
"""
import csv
import hashlib
import io
import re
from collections import Counter

from .stats import cohen_kappa

LABELS = ["correct", "plausible_overfitting", "incorrect", "uncertain"]


def normalize_diff(patch):
    """Strip hunk offsets and whitespace so equivalent patches deduplicate."""
    lines = []
    for line in (patch or "").splitlines():
        if line.startswith("@@"):
            lines.append("@@")
        elif line.startswith(("diff --git", "index ", "--- ", "+++ ")):
            lines.append(line.strip())
        elif line[:1] in "+-":
            lines.append(line[0] + re.sub(r"\s+", " ", line[1:]).strip())
    return "\n".join(lines)


def audit_candidates(records, include_unresolved_plausible=False):
    """Deduplicated resolved patches, optionally plus plausible unresolved."""
    seen = {}
    for record in records:
        plausible = record.get("patch_applied") and (
            record.get("fail_to_pass_total")
            and record.get("fail_to_pass_passed") == record.get("fail_to_pass_total"))
        if not record.get("resolved") and not (include_unresolved_plausible and plausible):
            continue
        normalized = normalize_diff(record.get("final_patch", ""))
        key = (record["instance_id"],
               hashlib.sha256(normalized.encode()).hexdigest()[:16])
        if key not in seen:
            seen[key] = {
                "audit_id": f"{record['instance_id']}::{key[1]}",
                "instance_id": record["instance_id"],
                "configs": [record["config"]],
                "resolved": bool(record.get("resolved")),
                "patch": record.get("final_patch", ""),
                "label_reviewer_1": "",
                "label_reviewer_2": "",
                "notes": "",
            }
        elif record["config"] not in seen[key]["configs"]:
            seen[key]["configs"].append(record["config"])
    return sorted(seen.values(), key=lambda c: c["audit_id"])


def export_audit_csv(candidates):
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["audit_id", "instance_id", "configs", "resolved",
                     "label_reviewer_1", "label_reviewer_2", "notes", "patch"])
    for candidate in candidates:
        writer.writerow([candidate["audit_id"], candidate["instance_id"],
                         "+".join(candidate["configs"]), candidate["resolved"],
                         candidate["label_reviewer_1"],
                         candidate["label_reviewer_2"], candidate["notes"],
                         candidate["patch"]])
    return output.getvalue()


def import_audit_csv(text):
    rows = list(csv.DictReader(io.StringIO(text)))
    for row in rows:
        for field in ("label_reviewer_1", "label_reviewer_2"):
            label = (row.get(field) or "").strip()
            if label and label not in LABELS:
                raise ValueError(f"invalid audit label {label!r} for {row['audit_id']}")
            row[field] = label
    return rows


def audit_summary(rows):
    labels_1 = [r["label_reviewer_1"] for r in rows if r["label_reviewer_1"]]
    paired = [(r["label_reviewer_1"], r["label_reviewer_2"]) for r in rows
              if r["label_reviewer_1"] and r["label_reviewer_2"]]
    summary = {
        "candidates": len(rows),
        "labelled_reviewer_1": len(labels_1),
        "label_counts": dict(Counter(labels_1)),
        "correct_rate_among_labelled": (
            labels_1.count("correct") / len(labels_1) if labels_1 else None),
        "paired_reviews": len(paired),
        "cohen_kappa": (cohen_kappa([p[0] for p in paired], [p[1] for p in paired])
                        if paired else None),
        "second_reviewer_available": bool(paired),
    }
    if not paired:
        summary["limitation"] = ("single reviewer only, no inter-rater agreement; "
                                 "uncertain cases remain uncertain")
    return summary
