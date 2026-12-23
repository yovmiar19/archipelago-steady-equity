"""Sandbox entrypoint for predicted-stocks-week-01 (Python 3.13, stdlib).

The grader sandbox is network-isolated with env_secrets: false. Its only
job is to copy the bind-by-receipt file PREDICTED.json from the repository
root (/bot) to /output/PREDICTED.json, byte for byte, so make.fun can read
the bound agent's signed window snapshot from predicted.gg. The live
trading bot is bot.py, which runs on the entrant's own machine.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def main() -> int:
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    output_dir.mkdir(parents=True, exist_ok=True)
    source = bot_dir / "PREDICTED.json"
    if not source.is_file():
        print(f"PREDICTED.json missing in {bot_dir}", file=sys.stderr)
        return 1
    shutil.copyfile(source, output_dir / "PREDICTED.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
