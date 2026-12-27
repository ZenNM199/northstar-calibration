"""Sandbox entrypoint: copy the bind receipt to /output, nothing else.

The live bot runs outside the sandbox (bot/northstar.py); the grading
sandbox has no network and no secrets, so this file only moves
PREDICTED.json from the repository root to /output/PREDICTED.json,
byte for byte, on every run.
"""

import os
import shutil
import sys


def main() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    source = os.path.join(os.environ.get("MAKEFUN_BOT_DIR", here), "PREDICTED.json")
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    os.makedirs(out_dir, exist_ok=True)
    try:
        shutil.copyfile(source, os.path.join(out_dir, "PREDICTED.json"))
    except OSError as exc:
        print(f"cannot copy {source}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
