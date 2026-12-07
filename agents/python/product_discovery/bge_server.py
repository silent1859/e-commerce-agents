# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "fastapi>=0.115,<1",
#     "uvicorn>=0.34,<1",
#     "sentence-transformers==3.4.1",
#     "transformers==4.48.3",
#     "torch>=2.6,<3",
#     "sentencepiece>=0.2,<1",
# ]
# ///
"""Serve a local BGE-M3 snapshot through an OpenAI-compatible embeddings API."""

from __future__ import annotations

import argparse
import asyncio
import base64
import math
import os
import struct
from contextlib import asynccontextmanager
from pathlib import Path
from secrets import compare_digest
from typing import TYPE_CHECKING, Annotated, Literal

import uvicorn
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sentence_transformers import SentenceTransformer

MODEL = "BAAI/bge-m3"
DIMENSION = 1024
MAX_TOKENS = 8192
MAX_BATCH = 32


class EmbeddingRequest(BaseModel):
    model: str
    input: str | Annotated[list[str], Field(min_length=1, max_length=MAX_BATCH)]
    encoding_format: Literal["float", "base64"] = "float"


def load_encoder(model_dir: Path, device: str) -> SentenceTransformer:
    from sentence_transformers import SentenceTransformer

    encoder = SentenceTransformer(
        str(model_dir.resolve(strict=True)),
        device=None if device == "auto" else device,
        local_files_only=True,
        trust_remote_code=False,
    )
    if encoder.get_sentence_embedding_dimension() != DIMENSION:
        raise ValueError(f"{MODEL} must produce {DIMENSION}-dimensional embeddings")
    encoder.max_seq_length = MAX_TOKENS
    return encoder


def encode(encoder: SentenceTransformer, texts: list[str], batch_size: int) -> tuple[list[list[float]], int]:
    token_counts = [
        len(ids) for ids in encoder.tokenizer(texts, truncation=False, padding=False, verbose=False)["input_ids"]
    ]
    if max(token_counts) > MAX_TOKENS:
        raise HTTPException(400, f"Each input must contain at most {MAX_TOKENS} tokens")
    vectors = encoder.encode(
        texts,
        batch_size=batch_size,
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    ).tolist()
    if len(vectors) != len(texts) or any(
        len(vector) != DIMENSION or not math.isclose(math.hypot(*vector), 1.0, rel_tol=1e-4) for vector in vectors
    ):
        raise RuntimeError("BGE-M3 produced invalid embeddings")
    return vectors, sum(token_counts)


def create_app(model_dir: Path, *, device: str = "auto", batch_size: int = 4, api_key: str = "") -> FastAPI:
    expected_auth = f"Bearer {api_key}".encode() if api_key else None

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.encoder = await run_in_threadpool(load_encoder, model_dir, device)
        app.state.inference_lock = asyncio.Lock()
        yield

    app = FastAPI(title="BGE-M3 Embeddings", lifespan=lifespan)

    @app.get("/health")
    async def health() -> dict[str, str | int]:
        return {"status": "ok", "model": MODEL, "dimension": DIMENSION}

    @app.post("/v1/embeddings")
    async def embeddings(
        request: EmbeddingRequest,
        authorization: Annotated[str, Header()] = "",
    ) -> dict[str, object]:
        if expected_auth is not None and not compare_digest(authorization.encode(), expected_auth):
            raise HTTPException(401, "Invalid embedding API key", headers={"WWW-Authenticate": "Bearer"})
        if request.model != MODEL:
            raise HTTPException(404, f"Model {request.model!r} is unavailable")
        texts = [request.input] if isinstance(request.input, str) else request.input
        if any(not item.strip() for item in texts):
            raise HTTPException(400, "Embedding inputs must contain text")

        async with app.state.inference_lock:
            vectors, tokens = await run_in_threadpool(encode, app.state.encoder, texts, batch_size)
        data = []
        for index, vector in enumerate(vectors):
            embedding: str | list[float] = vector
            if request.encoding_format == "base64":
                embedding = base64.b64encode(struct.pack(f"<{DIMENSION}f", *vector)).decode("ascii")
            data.append({"object": "embedding", "index": index, "embedding": embedding})
        return {
            "object": "list",
            "model": MODEL,
            "data": data,
            "usage": {"prompt_tokens": tokens, "total_tokens": tokens},
        }

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", required=True, type=Path, help="Local BGE-M3 model directory")
    parser.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
    parser.add_argument("--batch-size", type=int, choices=range(1, MAX_BATCH + 1), default=4)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if not args.model_dir.is_dir():
        parser.error(f"Model directory does not exist: {args.model_dir}")
    app = create_app(
        args.model_dir, device=args.device, batch_size=args.batch_size, api_key=os.getenv("EMBEDDING_API_KEY", "")
    )
    uvicorn.run(app, host=args.host, port=args.port, workers=1)


if __name__ == "__main__":
    main()
