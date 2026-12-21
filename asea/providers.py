"""Provider adapters behind the ASEA LLM protocol. No call happens by default.

Adapters require an explicit transport and an explicit budget cap. The
default transport performs real HTTPS requests, so constructing an adapter
is not enough to spend money: a caller must also supply an API key from the
environment and a positive budget cap approved by the user. Tests inject a
mock transport and never touch the network.

Every call records provider, requested model, returned model when available,
prompt template hash, token usage, latency, retries, finish reason, and cost
from a versioned price table. The budget guard estimates worst-case cost
before each call and refuses the call when it could exceed the cap.
"""
import hashlib
import json
import os
import time
import urllib.error
import urllib.request

from .prompts import (PROMPT_VERSION, SYSTEM_PROMPT, build_prompt, extract_diff,
                      parse_root_cause_response, template_hashes)
from .retrieval import approx_tokens

# Prices checked 2026-12-21, USD per million tokens, standard API tier.
# Recheck and freeze before any paid run. Version this table when it changes.
PRICE_TABLE_VERSION = "prices-2026-12-21"
PRICE_TABLE = {
    "claude-sonnet-5-5": {"input": 2.00, "output": 10.00},
    "gpt-6.2-sol": {"input": 2.00, "output": 10.00},
    "gemini-4-hydrogen": {"input": 1.50, "output": 7.50},
    "gpt-6-luna": {"input": 0.10, "output": 0.50},
    "claude-haiku-5-5": {"input": 0.10, "output": 0.50},
}


class BudgetExceeded(RuntimeError):
    pass


class ProviderError(RuntimeError):
    pass


def estimate_cost_usd(model, input_tokens, output_tokens):
    price = PRICE_TABLE.get(model)
    if price is None:
        raise ProviderError(f"no price table entry for model {model}")
    return (input_tokens * price["input"] + output_tokens * price["output"]) / 1_000_000


class BudgetGuard:
    """Hard cap. Refuses a call whose worst-case cost could exceed the cap."""

    def __init__(self, cap_usd):
        if cap_usd is None or cap_usd <= 0:
            raise BudgetExceeded("a positive approved budget cap is required")
        self.cap_usd = float(cap_usd)
        self.spent_usd = 0.0

    def check(self, model, prompt_text, max_output_tokens):
        worst = estimate_cost_usd(model, approx_tokens(prompt_text), max_output_tokens)
        if self.spent_usd + worst > self.cap_usd:
            raise BudgetExceeded(
                f"call worst-case ${worst:.4f} would exceed cap ${self.cap_usd:.2f} "
                f"with ${self.spent_usd:.4f} already spent")
        return worst

    def record(self, actual_cost_usd):
        self.spent_usd += actual_cost_usd


def http_transport(url, headers, payload, timeout_s=120):
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return response.status, json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")
        return exc.code, {"error": body[:2000]}


class BaseAdapter:
    provider = "base"

    def __init__(self, model, budget_cap_usd, api_key=None, transport=None,
                 max_output_tokens=4000, temperature=0.0, max_retries=2,
                 timeout_s=120, sleeper=time.sleep):
        self.model = model
        self.api_key = api_key
        self.transport = transport or http_transport
        self.max_output_tokens = max_output_tokens
        self.temperature = temperature
        self.max_retries = max_retries
        self.timeout_s = timeout_s
        self.sleeper = sleeper
        self.budget = BudgetGuard(budget_cap_usd)
        self.calls = []

    def _request(self, prompt):  # returns url, headers, payload
        raise NotImplementedError

    def _parse(self, body):  # returns text, usage dict, returned model, finish reason
        raise NotImplementedError

    def _call(self, operation, prompt):
        if not self.api_key:
            raise ProviderError(f"{self.provider} API key is not configured")
        self.budget.check(self.model, SYSTEM_PROMPT + prompt, self.max_output_tokens)
        url, headers, payload = self._request(prompt)
        started = time.time()
        retries = 0
        while True:
            status, body = self.transport(url, headers, payload, self.timeout_s)
            if status == 200:
                break
            if status in (429, 500, 502, 503, 504) and retries < self.max_retries:
                retries += 1
                self.sleeper(min(2 ** retries, 30))
                continue
            raise ProviderError(f"{self.provider} HTTP {status}: {str(body)[:500]}")
        text, usage, returned_model, finish_reason = self._parse(body)
        input_tokens = usage.get("input_tokens", approx_tokens(SYSTEM_PROMPT + prompt))
        output_tokens = usage.get("output_tokens", approx_tokens(text))
        cost = estimate_cost_usd(self.model, input_tokens, output_tokens)
        self.budget.record(cost)
        self.calls.append({
            "provider": self.provider,
            "model": self.model,
            "returned_model": returned_model,
            "operation": operation,
            "prompt_version": PROMPT_VERSION,
            "template_hash": template_hashes()[operation],
            "prompt_hash": hashlib.sha256(prompt.encode()).hexdigest(),
            "input_tokens_approx": input_tokens,
            "output_tokens_approx": output_tokens,
            "cached_tokens": usage.get("cached_tokens"),
            "temperature": self.temperature,
            "max_output_tokens": self.max_output_tokens,
            "latency_s": round(time.time() - started, 3),
            "retries": retries,
            "finish_reason": finish_reason,
            "cost_usd": cost,
            "price_table_version": PRICE_TABLE_VERSION,
        })
        return text

    def root_cause(self, context):
        prompt = build_prompt("root_cause", context)
        text = self._call("root_cause", prompt)
        try:
            return parse_root_cause_response(text)
        except ValueError:
            # One schema-repair retry, counted as a normal paid call.
            repair = prompt + ("\n\nYour previous response was not valid JSON "
                               "matching the schema. Respond with JSON only.")
            return parse_root_cause_response(self._call("root_cause", repair))

    def generate_patch(self, context, root_cause):
        prompt = build_prompt("generate_patch", context, root_cause=root_cause)
        return extract_diff(self._call("generate_patch", prompt))

    def revise_patch(self, context, root_cause, previous_patch, failure):
        prompt = build_prompt("revise_patch", context, root_cause=root_cause,
                              previous_patch=previous_patch, failure=failure)
        return extract_diff(self._call("revise_patch", prompt))


class AnthropicAdapter(BaseAdapter):
    provider = "anthropic"

    def _request(self, prompt):
        return ("https://api.anthropic.com/v1/messages",
                {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"},
                {"model": self.model, "max_tokens": self.max_output_tokens,
                 "temperature": self.temperature, "system": SYSTEM_PROMPT,
                 "messages": [{"role": "user", "content": prompt}]})

    def _parse(self, body):
        text = "".join(block.get("text", "") for block in body.get("content", [])
                       if block.get("type") == "text")
        usage = body.get("usage", {})
        return text, {"input_tokens": usage.get("input_tokens"),
                      "output_tokens": usage.get("output_tokens"),
                      "cached_tokens": usage.get("cache_read_input_tokens")}, \
            body.get("model"), body.get("stop_reason")


class OpenAIAdapter(BaseAdapter):
    provider = "openai"

    def _request(self, prompt):
        return ("https://api.openai.com/v1/chat/completions",
                {"Authorization": f"Bearer {self.api_key}"},
                {"model": self.model, "max_tokens": self.max_output_tokens,
                 "temperature": self.temperature,
                 "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                              {"role": "user", "content": prompt}]})

    def _parse(self, body):
        choice = (body.get("choices") or [{}])[0]
        text = (choice.get("message") or {}).get("content", "")
        usage = body.get("usage", {})
        return text, {"input_tokens": usage.get("prompt_tokens"),
                      "output_tokens": usage.get("completion_tokens"),
                      "cached_tokens": (usage.get("prompt_tokens_details") or {}).get("cached_tokens")}, \
            body.get("model"), choice.get("finish_reason")


class GeminiAdapter(BaseAdapter):
    provider = "gemini"

    def _request(self, prompt):
        return (f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
                {"x-goog-api-key": self.api_key},
                {"systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                 "contents": [{"parts": [{"text": prompt}]}],
                 "generationConfig": {"temperature": self.temperature,
                                      "maxOutputTokens": self.max_output_tokens}})

    def _parse(self, body):
        candidate = (body.get("candidates") or [{}])[0]
        parts = (candidate.get("content") or {}).get("parts", [])
        text = "".join(part.get("text", "") for part in parts)
        usage = body.get("usageMetadata", {})
        return text, {"input_tokens": usage.get("promptTokenCount"),
                      "output_tokens": usage.get("candidatesTokenCount"),
                      "cached_tokens": usage.get("cachedContentTokenCount")}, \
            body.get("modelVersion"), candidate.get("finishReason")


ADAPTERS = {"anthropic": AnthropicAdapter, "openai": OpenAIAdapter,
            "gemini": GeminiAdapter}
ENV_KEYS = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY",
            "gemini": "GEMINI_API_KEY"}


def make_adapter(provider, model, budget_cap_usd, transport=None):
    """Build an adapter. Budget cap is mandatory and must be user-approved."""
    if provider not in ADAPTERS:
        raise ProviderError(f"unknown provider {provider}")
    api_key = os.environ.get(ENV_KEYS[provider])
    return ADAPTERS[provider](model, budget_cap_usd, api_key=api_key,
                              transport=transport)
