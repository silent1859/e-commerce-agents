"""Rebuild active products using the same atomic child writer as incremental sync."""

import asyncio
import logging

from product_discovery.embedding_sync import run


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    if await run(once=True, interval=0, force=True):
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
