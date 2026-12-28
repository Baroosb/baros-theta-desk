"""Sandbox entrypoint: hand the bind receipt to the grader.

The make.fun sandbox runs offline with no secrets. All it needs from this
repository is PREDICTED.json, copied byte for byte from the repo root
(/bot) to /output/PREDICTED.json. The live bot is python/bot.py and runs
on the entrant's own machine during the race week.
"""

import os
import shutil
import sys
from pathlib import Path


def main() -> int:
    # Authored for Baros Theta Desk: deterministic copy, nothing else.
    repo = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    output.mkdir(parents=True, exist_ok=True)
    source = repo / "PREDICTED.json"
    if not source.is_file():
        print(f"PREDICTED.json missing in {repo}", file=sys.stderr)
        return 1
    shutil.copyfile(source, output / "PREDICTED.json")
    print("PREDICTED.json copied to output")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
