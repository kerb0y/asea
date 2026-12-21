"""Retrieval configurations B0 to B4.

B0: issue plus repository tree only.
B1: semantic retrieval, TF-IDF cosine over symbol chunks.
B2: structural retrieval, lexical seeds plus graph expansion.
B3: hybrid fusion of semantic, lexical, and structural scores.
B4: B3 context, plus the execution-guided revision loop in the pipeline.
"""
import math
import re
from collections import Counter, defaultdict

TOKEN_RE = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*")
STOPWORDS = {
    "the", "a", "an", "is", "are", "when", "with", "for", "and", "or", "to",
    "of", "in", "on", "it", "this", "that", "should", "but", "not", "be",
    "returns", "return", "value", "values", "using", "used", "use",
}


def tokenize(text: str) -> list:
    tokens = []
    for raw in TOKEN_RE.findall(text or ""):
        for part in re.split(r"_|(?<=[a-z])(?=[A-Z])", raw):
            token = part.lower()
            if len(token) > 2 and token not in STOPWORDS:
                tokens.append(token)
    return tokens


def approx_tokens(text: str) -> int:
    """Conservative provider-token estimate.

    Whitespace word count underestimates BPE tokens for source code, where
    punctuation, operators, and indentation also tokenize. Measured on dev
    repositories, code averages about 10.8 characters per whitespace word.
    Taking the maximum of 1.5 tokens per word and one token per 3 characters
    intentionally overestimates, so the context budget and the budget guard
    err on the safe side. Real usage from provider responses replaces this
    estimate whenever available.
    """
    text = text or ""
    if not text:
        return 0
    return max(1, math.ceil(max(len(text.split()) * 1.5, len(text) / 3.0)))


def _symbol_text(symbol) -> str:
    # Field weighting chosen on Lite dev: name and path matter more than body.
    return ((f"{symbol.qualname} " * 5) + (f"{symbol.file} " * 3)
            + (f"{symbol.docstring} " * 2) + symbol.source)


def _semantic_docs(index):
    cached = getattr(index, "_semantic_docs_cache", None)
    if cached is not None:
        return cached
    docs = {}
    df = Counter()
    for symbol in index.symbols.values():
        if symbol.kind == "module":
            continue
        counts = Counter(tokenize(_symbol_text(symbol)))
        docs[symbol.symbol_id] = counts
        for token in counts:
            df[token] += 1
    index._semantic_docs_cache = (docs, df)
    return docs, df


def semantic_scores(index, issue: str) -> dict:
    """TF-IDF cosine between the issue and each symbol chunk."""
    docs, df = _semantic_docs(index)
    total = max(len(docs), 1)

    def vector(counts):
        return {
            token: (1 + math.log(count)) * math.log(1 + total / (1 + df[token]))
            for token, count in counts.items()
        }

    query = vector(Counter(tokenize(issue)))
    query_norm = math.sqrt(sum(v * v for v in query.values())) or 1.0
    scores = {}
    for symbol_id, counts in docs.items():
        vec = vector(counts)
        dot = sum(query.get(t, 0.0) * v for t, v in vec.items())
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        scores[symbol_id] = dot / (query_norm * norm)
    return scores


def lexical_scores(index, issue: str) -> dict:
    issue_tokens = set(tokenize(issue))
    scores = {}
    for symbol in index.symbols.values():
        if symbol.kind == "module":
            continue
        cache = getattr(index, "_lexical_token_cache", None)
        if cache is None:
            cache = index._lexical_token_cache = {}
        if symbol.symbol_id not in cache:
            cache[symbol.symbol_id] = (set(tokenize(symbol.qualname)),
                                       set(tokenize(symbol.source)))
        name_tokens, body_tokens = cache[symbol.symbol_id]
        score = 3.0 * len(issue_tokens & name_tokens) + 1.0 * len(issue_tokens & body_tokens)
        if score > 0:
            scores[symbol.symbol_id] = score
    return scores


def identifier_scores(index, issue: str) -> dict:
    """Exact identifiers mentioned in backtick code spans in the issue."""
    names = set()
    for span in re.findall(r"`([^`]{2,80})`", issue or ""):
        names.update(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", span))
    scores = {}
    for symbol in index.symbols.values():
        if symbol.kind == "module":
            continue
        if symbol.name in names:
            scores[symbol.symbol_id] = 1.0
        elif any(name in symbol.qualname for name in names if len(name) > 4):
            scores[symbol.symbol_id] = 0.5
    return scores


def structural_scores(index, issue: str) -> dict:
    """Lexical seeds expanded over callers, callees, parents, and siblings."""
    seeds = dict(sorted(lexical_scores(index, issue).items(),
                        key=lambda kv: -kv[1])[:20])
    if not seeds:
        return {}
    peak = max(seeds.values())
    scores = defaultdict(float)
    for symbol_id, score in seeds.items():
        scores[symbol_id] += score / peak
    for symbol_id, score in seeds.items():
        base = score / peak
        symbol = index.symbols[symbol_id]
        neighbours = []
        neighbours.extend(index.call_edges.get(symbol_id, []))
        neighbours.extend(index.callers.get(symbol_id, []))
        if symbol.parent:
            neighbours.append(symbol.parent)
        for neighbour in neighbours:
            if neighbour in index.symbols and index.symbols[neighbour].kind != "module":
                scores[neighbour] += 0.1 * base
    return dict(scores)


def _normalize(scores: dict) -> dict:
    if not scores:
        return {}
    peak = max(scores.values()) or 1.0
    return {k: v / peak for k, v in scores.items()}


def retrieve(index, issue: str, config: str, token_budget: int = 24000, top_k: int = 20) -> dict:
    config = config.upper()
    if config not in {"B0", "B1", "B2", "B3", "B4"}:
        raise ValueError(f"unknown config {config}")
    components = {}
    if config == "B0":
        ranked = []
    elif config == "B1":
        semantic = _normalize(semantic_scores(index, issue))
        components = {sid: {"semantic": round(s, 4), "lexical": 0.0, "structural": 0.0}
                      for sid, s in semantic.items()}
        ranked = sorted(semantic.items(), key=lambda kv: -kv[1])
    elif config == "B2":
        structural = _normalize(structural_scores(index, issue))
        lexical = _normalize(lexical_scores(index, issue))
        components = {sid: {"semantic": 0.0, "lexical": round(lexical.get(sid, 0.0), 4),
                            "structural": round(s, 4)} for sid, s in structural.items()}
        ranked = sorted(structural.items(), key=lambda kv: -kv[1])
    else:  # B3 and B4 share hybrid context
        semantic = _normalize(semantic_scores(index, issue))
        lexical = _normalize(lexical_scores(index, issue))
        structural = _normalize(structural_scores(index, issue))
        identifier = identifier_scores(index, issue)
        fused = {}
        for sid in set(semantic) | set(lexical) | set(structural) | set(identifier):
            fused[sid] = (0.70 * semantic.get(sid, 0.0)
                          + 0.20 * lexical.get(sid, 0.0)
                          + 0.10 * structural.get(sid, 0.0)
                          + 0.20 * identifier.get(sid, 0.0))
            components[sid] = {
                "semantic": round(semantic.get(sid, 0.0), 4),
                "lexical": round(lexical.get(sid, 0.0), 4),
                "structural": round(structural.get(sid, 0.0), 4),
                "identifier": round(identifier.get(sid, 0.0), 4),
            }
        ranked = sorted(fused.items(), key=lambda kv: -kv[1])

    ranked = [(sid, score) for sid, score in ranked if score > 0][:top_k]
    ranked_symbols = []
    context_parts = [f"Issue:\n{issue}", f"Repository tree:\n{index.tree_text()}"]
    used = approx_tokens("\n".join(context_parts))
    for sid, score in ranked:
        symbol = index.symbols[sid]
        entry = symbol.to_dict()
        entry["score"] = round(score, 4)
        entry["score_components"] = components.get(sid, {})
        ranked_symbols.append(entry)
        snippet = (f"\n--- {symbol.file}:{symbol.start_line}-{symbol.end_line} "
                   f"{symbol.qualname} ---\n{symbol.source}")
        cost = approx_tokens(snippet)
        if used + cost <= token_budget:
            context_parts.append(snippet)
            used += cost
    context_text = "\n".join(context_parts)
    if approx_tokens(context_text) > token_budget:
        # Header alone can exceed a small budget. Truncate so the reported
        # context never exceeds the configured token budget.
        low, high = 0, len(context_text)
        while low < high:
            mid = (low + high + 1) // 2
            if approx_tokens(context_text[:mid]) <= token_budget:
                low = mid
            else:
                high = mid - 1
        context_text = context_text[:low]
    ranked_files = []
    seen = set()
    for entry in ranked_symbols:
        if entry["file"] not in seen:
            seen.add(entry["file"])
            ranked_files.append({"file": entry["file"], "score": entry["score"]})
    return {
        "config": config,
        "ranked_symbols": ranked_symbols,
        "ranked_files": ranked_files,
        "context_text": context_text,
        "context_tokens_approx": approx_tokens(context_text),
        "token_budget": token_budget,
    }
