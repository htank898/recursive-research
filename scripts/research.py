#!/usr/bin/env python3
"""The recursive-research command. Needs only Python 3.9 or later and a signed-in claude command."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from recursive_research import cli

if __name__ == "__main__":
    sys.exit(cli.main())
