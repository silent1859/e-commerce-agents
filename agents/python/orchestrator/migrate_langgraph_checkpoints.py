"""Compatibility entry point for importing old LangGraph SQLite state."""

import argparse
import asyncio
from pathlib import Path

from shared.config import settings
from shared.migrate_langgraph_sqlite import main_async


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    asyncio.run(main_async(args.source, settings.LANGGRAPH_CHECKPOINT_SCHEMA))
