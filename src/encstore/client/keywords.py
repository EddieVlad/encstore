from __future__ import annotations

import re

from .crypto import token_for_keyword

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "have", "has", "had", "not", "but", "all", "can", "her", "his", "one",
    "our", "out", "you", "your", "they", "them", "then", "than", "into",
}
TEXT_EXTENSIONS = {".txt", ".md", ".csv", ".log"}


def extract_keywords(text: str) -> list[str]:
    seen: dict[str, None] = {}
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        if len(word) >= 3 and word not in STOPWORDS:
            seen.setdefault(word, None)
    return list(seen)


def tokens_for_text(k_search: bytes, text: str) -> list[str]:
    return [token_for_keyword(k_search, w) for w in extract_keywords(text)]


def token_for_query(k_search: bytes, query: str) -> str:
    words = extract_keywords(query)
    if len(words) != 1:
        raise ValueError("exact single-keyword search only")
    return token_for_keyword(k_search, words[0])
