"""MySQL text retrieval shared by the application and standalone MCP servers."""

from __future__ import annotations

import re

_STOPWORDS = {"a", "an", "and", "for", "in", "is", "of", "on", "or", "the", "to", "with"}


def search_terms(text: str | None) -> str:
    """Strip Boolean-mode operators embedded in user input."""
    words = re.findall(r"[^\W_]+", (text or "").casefold(), re.UNICODE)
    return " ".join(word for word in words if len(word) >= 2 and word not in _STOPWORDS)


def text_score(parameter: str) -> str:
    return (
        f"(MATCH(p.name, p.brand, p.description) AGAINST ({parameter} IN BOOLEAN MODE)"
        f" + 4 * MATCH(p.name) AGAINST ({parameter} IN BOOLEAN MODE)"
        f" + 2 * MATCH(p.brand) AGAINST ({parameter} IN BOOLEAN MODE))"
    )
