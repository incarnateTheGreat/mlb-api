"""Compatibility entry point; all execution and options live in eval.cli."""

import sys
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eval.cli import main

if __name__ == "__main__":
    raise SystemExit(main())