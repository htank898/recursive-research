#!/usr/bin/env python3
"""The SessionStart and Stop hook. See recursive_research/auto.py."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from recursive_research import auto

if __name__ == "__main__":
    auto.main()
