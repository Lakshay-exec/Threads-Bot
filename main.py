"""Local CLI runner for Threads-Bot (reuses the exact same serverless pipeline)."""
from __future__ import annotations

import json
import logging
import sys

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from agent.runner import run_agent

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)


def main() -> None:
    force = "--force" in sys.argv
    dry_run = "--dry-run" in sys.argv
    result = run_agent(force=force, dry_run=dry_run)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if result.get("status") == "error":
        sys.exit(1)


if __name__ == "__main__":
    main()
