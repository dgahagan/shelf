"""Refuse a git conflict marker in any tracked text file of this directory.

A merge that stopped leaves lines that begin with seven `<` or `>` and a space,
and `git add` takes them without a word. One got through a commit that way. The
row of `=` between them is not looked for: a heading in a text file looks the same.

`git grep` reads the working copy of tracked files and skips binary ones.
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Written in parts, so that this file holds no marker either.
MARKERS = ("<" * 7 + " ", ">" * 7 + " ")


def find_violations(root: Path = ROOT) -> list[str]:
    """`file:line:text` of every marker under `root`.

    Raises when git could not look: no answer is not a clean one.
    """
    patterns = [arg for marker in MARKERS for arg in ("-e", "^" + marker)]
    done = subprocess.run(["git", "grep", "-nI", "--no-color", *patterns, "--", "."],
                          cwd=root, capture_output=True, text=True, errors="replace")
    if done.returncode not in (0, 1):  # 1 is "nothing found"
        raise RuntimeError(f"git grep failed: {done.stderr.strip()}")
    return done.stdout.splitlines()


def main() -> int:
    violations = find_violations()
    if violations:
        print(f"Conflict markers: {len(violations)} line(s) left by a merge\n")
        for v in violations:
            print(f"  {v}")
        return 1
    print("Conflict markers: none.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
