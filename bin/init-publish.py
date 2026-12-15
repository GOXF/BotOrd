#!/usr/bin/env python3
"""Compatibility entry for RunNorm's offline intake."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runnorm.onboarding import cli

if __name__ == "__main__":
    cli("export")
