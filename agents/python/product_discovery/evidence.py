"""Pack ranked parent rows into a bounded semantic-search tool response."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from functools import lru_cache
from itertools import groupby
from pathlib import Path
from typing import Any

import tiktoken

BUDGET = 4000


@lru_cache(maxsize=1)
def _encoding() -> tiktoken.Encoding | None:
    # Match tiktoken's cache key so a cold, offline worker won't fetch a vocabulary.
    cache = os.getenv("TIKTOKEN_CACHE_DIR", os.path.join(tempfile.gettempdir(), "data-gym-cache"))
    url = b"https://openaipublic.blob.core.windows.net/encodings/cl100k_base.tiktoken"
    if cache and (Path(cache) / hashlib.sha1(url, usedforsecurity=False).hexdigest()).is_file():
        try:
            return tiktoken.get_encoding("cl100k_base")
        except Exception:
            logging.getLogger(__name__).warning("Tokenizer unavailable, using conservative JSON byte budget")
    return None


def token_count(value: Any) -> int:
    text = json.dumps(value, default=str)
    encoding = _encoding()
    return len(encoding.encode_ordinary(text)) if encoding else len(text)


def _add_evidence(item: dict, rows: list, allowance: int) -> None:
    best = rows[0]
    if not best["matched_chunk"]:
        full = {**item, "description": best["description"]}
        if best["specs"]:
            full["specs"] = best["specs"]
        if token_count(full) <= allowance:
            item.update(full)
            return
    # Keep the legacy best-hit fields. Never repeat that text in the extras.
    for i, row in enumerate(rows):
        text = row["matched_chunk"] or row["description"]
        if not text:
            continue

        def candidate(fragment: str) -> dict:
            if not row["matched_chunk"]:
                return {**item, "description": fragment}
            hit = {"matched_chunk": fragment, "chunk_index": row["chunk_index"], "chunk_type": row["chunk_type"]}
            if i == 0:
                return {**item, **hit}
            return {**item, "additional_chunks": [*item.get("additional_chunks", []), hit]}

        result = candidate(text)
        if token_count(result) <= allowance:
            item.update(result)
            continue
        # Only truncate the primary evidence. Extra chunks must fit intact.
        if i == 0:
            lo, hi = 0, len(text)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if token_count(candidate(text[:mid] + "...")) <= allowance:
                    lo = mid
                else:
                    hi = mid - 1
            if lo:
                item.update(candidate(text[:lo] + "..."))
    if best["matched_chunk"] and best["description"]:
        preview = best["description"][:150]
        if preview not in item.get("matched_chunk", "") and token_count({**item, "description": preview}) <= allowance:
            item["description"] = preview


def pack_products(rows: list) -> list[dict]:
    """Reserve core fields first, then share remaining space across parents."""
    items: list[dict] = []
    groups = []
    remaining = BUDGET - 2
    for pid, group in groupby(rows, key=lambda row: row["id"]):
        hits = list(group)
        r = hits[0]
        item = {
            "id": str(pid),
            "name": r["name"],
            "description": "",
            "category": r["category"],
            "brand": r["brand"],
            "price": float(r["price"]),
            "rating": float(r["rating"]),
            "similarity": round(float(r["similarity"]), 3) if r["similarity"] is not None else None,
            "score": round(float(r["score"]), 5),
            "image_url": r["image_url"],
        }
        cost = token_count(item) + 2
        if cost > remaining:
            break
        remaining -= cost
        items.append(item)
        groups.append(hits)
    for i, (item, hits) in enumerate(zip(items, groups, strict=True)):
        before = token_count(item)
        _add_evidence(item, hits, before + remaining // (len(items) - i))
        remaining -= token_count(item) - before
    while items and token_count(items) > BUDGET:
        items.pop()
    return items
