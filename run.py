#!/usr/bin/env python3
"""Convenience entry point.

    python run.py --max-pages 200 --years-back 5

Equivalent to `python -m crawler.cli` but runnable as a plain script, which
is the simplest thing for an agent/CLI to invoke.
"""
import sys

from crawler.cli import main

if __name__ == "__main__":
    sys.exit(main())
