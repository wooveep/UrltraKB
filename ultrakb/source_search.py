"""Pure matching over original units; native coordinates always refer to original text."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any

_QUERY_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "what",
        "how",
        "why",
        "who",
        "when",
        "where",
        "which",
        "this",
        "that",
        "these",
        "those",
        "from",
        "into",
        "about",
        "are",
        "was",
        "were",
        "can",
        "could",
        "does",
        "did",
        "have",
        "has",
        "had",
        "will",
        "would",
        "should",
        "give",
        "tell",
        "please",
        "use",
        "using",
    }
)


def _key(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def _tokens(text: str) -> frozenset[str]:
    return frozenset(re.findall(r"[a-z0-9_]{2,}|[\u3400-\u9fff]", _key(text)))


def _bm25_terms(text: str) -> list[str]:
    """Tokenize into English/numeric terms plus CJK unigrams and bigrams."""
    normalized = _key(text)
    terms: list[str] = []
    for run in re.findall(r"[a-z0-9_]{2,}|[\u3400-\u9fff]+", normalized):
        if run[0] <= "\u00ff":
            terms.append(run)
        else:
            terms.extend(run)
            if len(run) >= 2:
                terms.extend(run[i : i + 2] for i in range(len(run) - 1))
    return terms


_PHRASE_SPLIT_RE = re.compile(r"[\s,.;:!?()\[\]{}\"'/\\，。；：！？（）【】《》、]+")


def extract_query_terms(question: str) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
    """Return normalized query, informative lexical tokens, and exact search phrases."""
    normalized = _key(question).strip()
    raw_terms = _bm25_terms(normalized)
    informative = [t for t in raw_terms if t not in _QUERY_STOPWORDS]
    terms = tuple(dict.fromkeys(informative or raw_terms))
    phrases = tuple(
        dict.fromkeys(
            segment.strip()
            for segment in _PHRASE_SPLIT_RE.split(normalized)
            if len(segment.strip()) >= 2 and segment.strip() not in _QUERY_STOPWORDS
        )
    )
    return normalized, terms, phrases


def score_local_candidates(
    question: str,
    candidates: Sequence[dict[str, Any]],
    *,
    k1: float = 1.5,
    b: float = 0.75,
) -> list[dict[str, Any]]:
    """Zero-LLM BM25 + heading + exact substring scoring over local candidate dicts.

    Each candidate dict should supply ``title`` and ``text`` strings. Returns a
    score-sorted list of dicts with ``score``, ``matched_tokens``,
    ``matched_phrases``, ``token_coverage``, and ``candidate``.
    """
    if not candidates:
        return []
    normalized_query, query_terms, query_phrases = extract_query_terms(question)
    if not query_terms and not query_phrases:
        return [
            {
                "score": 0.0,
                "matched_tokens": 0,
                "matched_phrases": 0,
                "token_coverage": 0.0,
                "candidate": candidate,
            }
            for candidate in candidates
        ]

    doc_term_counts: list[Counter[str]] = []
    title_term_sets: list[set[str]] = []
    doc_keys: list[str] = []
    title_keys: list[str] = []
    doc_lengths: list[int] = []
    df: Counter[str] = Counter()

    for candidate in candidates:
        title = str(candidate.get("title", "") or "")
        text = str(candidate.get("text", "") or "")
        combined = f"{title}\n{text}" if title else text
        terms = _bm25_terms(combined)
        counts = Counter(terms)
        title_terms = set(_bm25_terms(title))
        doc_term_counts.append(counts)
        title_term_sets.append(title_terms)
        doc_keys.append(_key(combined))
        title_keys.append(_key(title))
        doc_lengths.append(max(1, len(terms)))
        for term in counts:
            df[term] += 1

    n_docs = len(candidates)
    avgdl = sum(doc_lengths) / max(1, n_docs)
    query_term_set = set(query_terms)

    scored: list[tuple[float, int, int, int, dict[str, Any]]] = []
    for idx, candidate in enumerate(candidates):
        counts = doc_term_counts[idx]
        title_terms = title_term_sets[idx]
        doc_key = doc_keys[idx]
        title_key = title_keys[idx]
        dl = doc_lengths[idx]

        bm25 = 0.0
        matched_tokens = 0
        title_hits = 0
        for term in query_terms:
            tf = counts.get(term, 0)
            if tf <= 0:
                continue
            matched_tokens += 1
            idf = math.log((n_docs - df[term] + 0.5) / (df[term] + 0.5) + 1.0)
            denom = tf + k1 * (1.0 - b + b * (dl / avgdl))
            weight = 1.5 if len(term) >= 2 else 0.7
            bm25 += idf * ((tf * (k1 + 1.0)) / denom) * weight
            if term in title_terms:
                title_hits += 1

        matched_phrases = sum(1 for phrase in query_phrases if phrase in doc_key)
        title_phrase_hits = sum(1 for phrase in query_phrases if phrase in title_key)
        full_query_hit = 1 if len(normalized_query) >= 3 and normalized_query in doc_key else 0

        # Require either an exact phrase match, a multi-char token match, or >=2 CJK chars.
        has_multi_char = any(len(t) > 1 and counts.get(t, 0) > 0 for t in query_term_set)
        if matched_phrases == 0 and not has_multi_char and matched_tokens < 2:
            total = 0.0
        else:
            total = (
                bm25
                + title_hits * 1.25
                + matched_phrases * 1.8
                + title_phrase_hits * 1.5
                + full_query_hit * 3.0
            )
            boost = float(candidate.get("boost", 0.0) or 0.0)
            if total > 0.0 or boost > 0.0:
                total += boost

        coverage = matched_tokens / max(1, len(query_terms))
        scored.append(
            (
                total,
                matched_phrases,
                matched_tokens,
                -idx,
                {
                    "score": total,
                    "matched_tokens": matched_tokens,
                    "matched_phrases": matched_phrases,
                    "token_coverage": coverage,
                    "candidate": candidate,
                },
            )
        )

    scored.sort(key=lambda row: (row[0], row[1], row[2], row[3]), reverse=True)
    return [row[4] for row in scored]


def is_high_confidence_local_hit(
    ranked: Sequence[dict[str, Any]],
    *,
    min_score: float = 2.5,
    min_coverage: float = 0.5,
) -> bool:
    """Return True when top local lexical hits are strong enough to skip LLM beam search."""
    if not ranked:
        return False
    top = ranked[0]
    if top["score"] < min_score:
        return False
    if top["matched_phrases"] >= 1 and top["token_coverage"] >= min_coverage:
        return True
    return top["matched_tokens"] >= 2 and top["token_coverage"] >= 0.6


@dataclass(frozen=True)
class SourceUnit:
    location: dict
    text: str
    key: str
    tokens: frozenset[str]
    heading_tokens: frozenset[str]


def original_units(raw: list[dict] | dict | str) -> Iterator[tuple[dict, str]]:
    if isinstance(raw, list):
        for page in raw:
            yield {"pages": str(page["page"])}, page.get("content", "")
    elif isinstance(raw, dict) and raw.get("blocks"):
        for block in raw["blocks"]:
            yield (
                {"blocks": str(block["ordinal"])},
                "".join(raw["text"][a:b] for a, b in block["source_spans"]),
            )
    else:
        text = raw["text"] if isinstance(raw, dict) else raw
        # Whole paragraphs retain original offsets, including non-ASCII normalization.
        for match in re.finditer(r"[^\n]+(?:\n(?!\n)[^\n]+)*", text):
            yield {"chars": f"{match.start()}:{match.end()}"}, match[0]


class SourceSearch:
    """Index original units once for both topic and arbitrary literal matching."""

    def __init__(self, raw: list[dict] | dict | str) -> None:
        self.raw = raw
        self.units = tuple(
            SourceUnit(
                location,
                text,
                _key(text),
                _tokens(text),
                _tokens(" ".join(re.findall(r"(?m)^#{1,6}\s+(.+)$", text))),
            )
            for location, text in original_units(raw)
        )
        self.by_token: dict[str, set[int]] = {}
        self.by_character: dict[str, set[int]] = {}
        for ordinal, unit in enumerate(self.units):
            for token in unit.tokens:
                self.by_token.setdefault(token, set()).add(ordinal)
            for character in set(unit.key):
                self.by_character.setdefault(character, set()).add(ordinal)


def search_units(
    index: SourceSearch, terms: list[str], *, literal_only: bool = False
) -> list[dict]:
    """Rank phrases, evidenced headings and topic coverage; never infer semantic completeness."""
    phrases = tuple(dict.fromkeys(_key(term).strip() for term in terms if term.strip()))
    tokens = _tokens(" ".join(phrases))
    candidates: set[int] = set()
    for token in tokens:
        candidates.update(index.by_token.get(token, ()))
    # Literal search includes short fields, all scripts and substrings within words.
    # A phrase's least common character gives a safe indexed candidate superset.
    for phrase in phrases:
        character_hits: list[set[int]] = [index.by_character.get(c, set()) for c in set(phrase)]
        literal_hits: set[int] = min(character_hits, key=len)
        candidates.update(literal_hits)
    ranked = []
    for ordinal in candidates:
        unit = index.units[ordinal]
        matched = [
            term
            for term, key in zip(terms, map(_key, terms))
            if key.strip() and key.strip() in unit.key
        ]
        overlap = tokens & unit.tokens
        if not matched and (literal_only or not overlap):
            continue
        # A lone common Chinese character is not enough to locate an update.
        if not matched and not any(len(t) > 1 for t in overlap) and len(overlap) < 2:
            continue
        score = (len(matched), len(tokens & unit.heading_tokens), len(overlap), -len(unit.text))
        ranked.append(
            (
                score,
                ordinal,
                {"location": unit.location, "matched_terms": matched, "text": unit.text},
            )
        )
    ranked.sort(key=lambda row: (tuple(-n for n in row[0]), row[1]))
    return [hit for _, _, hit in ranked]
