#!/usr/bin/env python3
"""Tripwire lint: the Docker Hub page text stays under the size limit.

The publish workflow sends DOCKERHUB_README.md to Docker Hub, and its step cuts
the text at 25,000 bytes (UTF-8 bytes, not characters) without failing: before
0.164.0 the last link on the page ended in `/issue`. The limit here is a little
lower, so that the lint is red before anything is lost.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIMIT = 24_900


def find_violations(root: Path = ROOT, limit: int = LIMIT) -> list[str]:
    size = len((root / "DOCKERHUB_README.md").read_bytes())
    if size <= limit:
        return []
    return [f"DOCKERHUB_README.md is {size:,} bytes, {size - limit:,} over the limit of {limit:,}: "
            "shorten its feature lines (Docker Hub gets only the first 25,000 bytes)"]


def main() -> int:
    violations = find_violations()
    if violations:
        print("Docker Hub text lint: the page text is too long\n")
        for v in violations:
            print(f"  {v}")
        return 1
    print("Docker Hub text lint: the page text fits.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
