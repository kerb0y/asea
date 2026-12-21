# ASEA

Autonomous Software Engineering Agent by [kerb0y](https://github.com/kerb0y).

ASEA is a Python-only, issue-driven bug repair system built around one rule: generated code is never trusted until it passes verification. It indexes a repository with the standard library AST, retrieves relevant symbols with hybrid structural-semantic ranking, asks an LLM for an evidence-constrained root cause and a minimal patch, applies the patch in a disposable copy, runs tests, and revises within strict limits using sanitized execution feedback.

Everything in this repository runs at no cost by default. The demo, tests, retrieval evaluation, experiment runner, statistics, grading planner, audit tools, pilot runner dry-run, and static analysis use only the Python standard library and a deterministic mock LLM. Provider adapters exist behind the same interface, but they refuse to run without an explicit budget cap and API keys from the environment.

## Why this exists

Most code-generation demos stop at producing a patch. ASEA is built around the harder parts: finding the right code in a large repository, proving the root cause claim points at real symbols, keeping hidden benchmark data out of generation, separating infrastructure failure from patch failure, auditing resolved patches for overfitting, and reporting cost with explicit denominators.

## Architecture

```mermaid
flowchart LR
    A[Issue] --> B[Sanitizer and leakage guard]
    B --> C[AST repository index]
    C --> D[Hybrid retrieval B0 to B4]
    D --> E[Root cause with evidence]
    E --> F[Minimal patch]
    F --> G[Patch validator]
    G --> H[Disposable copy verification]
    H -->|pass| I[Verified report]
    H -->|fail, B4 only| J[Revision with sanitized feedback]
    J --> F
```

The pipeline is deterministic except for three LLM decision points: root cause, patch generation, and patch revision. States are imported, indexed, localized, analyzed, patch proposed, verifying, revising, verified, failed, and needs human. The original repository is hashed before and after every run and must remain unchanged. Human approval is required before any patch touches a real repository.

## Retrieval configurations

B0 is issue plus repository tree only. B1 is semantic retrieval with field-weighted TF-IDF over symbol chunks. B2 is structural retrieval with lexical seeds expanded over callers, callees, and containing classes. B3 is hybrid fusion of semantic, lexical, structural, and exact identifier scores, with every component logged. B4 uses the B3 context and adds execution-guided revision, up to three attempts.

On 23 SWE-bench Lite development instances, after development-only tuning, B1 reached file MRR 0.657, B2 file MRR 0.339, and B3 hybrid file MRR 0.674 with symbol MRR 0.499. These are development numbers from a small tuned set, not formal benchmark results.

## Quickstart

```bash
python3 run_demo.py
python3 -m unittest discover -s tests
python3 scan_static.py asea
python3 run_pilot.py
python3 build_dashboard.py demo-output/demo-b3.json demo-output/demo-b4.json --experiment demo-output/mock-experiment/experiment_results.json --out demo-output/dashboard.html
```

The demo repairs a buggy pricing fixture. B3 verifies in one attempt, and B4 with a deliberately wrong first mock patch verifies after one revision. The pilot runner is dry-run by default and prints a cost plan without calling any API.

## What is included

Repository intelligence with AST symbol indexing and name-based call edges. Hybrid retrieval with conservative token budgeting. Versioned prompt templates frozen by hash, with untrusted-input instructions. Anthropic, OpenAI, and Gemini adapters with a worst-case budget guard, retry policy, and full call metadata. Experiment records, paired bootstrap, exact McNemar, Wilcoxon signed-rank, Holm correction, Cohen kappa, and report generation. Grouped grading jobs with checkpoint resume and resource stop guards. Manual patch audit deduplication and label sheets. Static analysis and security checks where every finding stays labelled potential until execution confirms it.

## Safety and honesty rules

Issue text and repository content are untrusted input. Hidden benchmark fields such as gold patches, test patches, and FAIL_TO_PASS lists never enter generation context. Patches that touch test files, escape the repository, or exceed size limits are rejected. Passing tests are reported as verified against those tests, never as proof of correctness. Infrastructure failures are recorded separately from patch failures, and failed executions are never hidden.

## Limitations

The mock LLM knows the demo fixture and proves pipeline mechanics, not repair capability. TF-IDF stands in for embedding retrieval so the project stays dependency-free. Call edges are name-based heuristics, not type-aware resolution. The local verifier runs tests in a copied directory with a timeout and is not a production sandbox for untrusted code. Benchmark grading needs staged containers and one worker on modest hardware.

## Project status

Portfolio project, actively developed at no cost. Next steps are a local CLI for arbitrary repositories and embedding retrieval behind the existing B1 interface. A static dashboard (`build_dashboard.py`) renders runs, ranked symbols, root-cause evidence, diffs, attempts, experiment summaries, and static findings into one self-contained HTML page.
