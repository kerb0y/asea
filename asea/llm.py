"""Provider-agnostic LLM interface with three decision points, plus mocks.

No paid API is used anywhere in this package. A real provider adapter would
implement the same protocol and record the same call metadata.
"""
import hashlib
import time
from typing import Protocol

from .retrieval import approx_tokens

CORRECT_PATCH = """diff --git a/pricing/core.py b/pricing/core.py
--- a/pricing/core.py
+++ b/pricing/core.py
@@ -5,7 +5,7 @@ def apply_discount(price, percent):
     \"\"\"Return price after a percent discount. apply_discount(200, 10) is 180.\"\"\"
     if percent < 0 or percent > 100:
         raise ValueError("percent must be between 0 and 100")
-    return price - percent
+    return price * (1 - percent / 100)
 
 
 def total_with_tax(price, percent, tax_rate):
"""

WRONG_PATCH = """diff --git a/pricing/core.py b/pricing/core.py
--- a/pricing/core.py
+++ b/pricing/core.py
@@ -5,7 +5,7 @@ def apply_discount(price, percent):
     \"\"\"Return price after a percent discount. apply_discount(200, 10) is 180.\"\"\"
     if percent < 0 or percent > 100:
         raise ValueError("percent must be between 0 and 100")
-    return price - percent
+    return price - percent / 100
 
 
 def total_with_tax(price, percent, tax_rate):
"""


class LLMClient(Protocol):
    provider: str
    model: str
    calls: list

    def root_cause(self, context: dict) -> dict: ...
    def generate_patch(self, context: dict, root_cause: dict) -> str: ...
    def revise_patch(self, context: dict, root_cause: dict, previous_patch: str,
                     failure: dict) -> str: ...


class MockLLM:
    """Deterministic mock. Correct for the demo fixture discount bug."""

    provider = "mock"
    model = "mock-deterministic-1"

    def __init__(self, broken_first: bool = False):
        self.broken_first = broken_first
        self.calls = []
        self._patch_calls = 0

    def _record(self, operation, prompt_text, output_text, started):
        self.calls.append({
            "provider": self.provider,
            "model": self.model,
            "operation": operation,
            "prompt_hash": hashlib.sha256(prompt_text.encode()).hexdigest(),
            "input_tokens_approx": approx_tokens(prompt_text),
            "output_tokens_approx": approx_tokens(output_text),
            "latency_s": round(time.time() - started, 6),
        })

    def root_cause(self, context: dict) -> dict:
        started = time.time()
        ranked = context.get("ranked_symbols", [])
        top = ranked[0] if ranked else None
        evidence = []
        if top:
            evidence.append({
                "symbol_id": top["symbol_id"], "file": top["file"],
                "start_line": top["start_line"], "end_line": top["end_line"],
            })
        result = {
            "hypothesis": (
                "The discount calculation subtracts the percent value directly "
                "instead of subtracting that percentage of the price."
            ),
            "candidate_symbols": [top["symbol_id"]] if top else [],
            "evidence": evidence,
            "alternatives": ["Tax calculation applies the rate to the wrong base."],
            "uncertainty": "low" if top else "high",
            "missing_information": [] if top else ["No retrieved symbol evidence."],
        }
        self._record("root_cause", context.get("context_text", ""), str(result), started)
        return result

    def generate_patch(self, context: dict, root_cause: dict) -> str:
        started = time.time()
        self._patch_calls += 1
        patch = WRONG_PATCH if (self.broken_first and self._patch_calls == 1) else CORRECT_PATCH
        self._record("generate_patch", context.get("context_text", ""), patch, started)
        return patch

    def revise_patch(self, context: dict, root_cause: dict, previous_patch: str,
                     failure: dict) -> str:
        started = time.time()
        prompt = context.get("context_text", "") + "\n" + previous_patch + "\n" + str(failure)
        self._record("revise_patch", prompt, CORRECT_PATCH, started)
        return CORRECT_PATCH
