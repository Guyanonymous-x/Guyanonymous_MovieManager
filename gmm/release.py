"""Make a numbered release folder: !releases/V1, V2, V3, ...

The release is exported from the last git commit with ``git archive``, so
only committed files are included; config.json, data/ and anything else
git ignores can never end up in a release.

Usage (from the project folder)::

    python -m gmm.release            # next number
    python -m gmm.release --dry-run  # show what would happen
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import re
import subprocess
import sys
import tarfile
from pathlib import Path

from . import __version__
from .config import PROJECT_ROOT

RELEASES = PROJECT_ROOT / "!releases"


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=PROJECT_ROOT, check=True,
                          capture_output=True, text=True).stdout.strip()


def next_number() -> int:
    nums = [int(m.group(1)) for p in RELEASES.glob("V*") if (m := re.fullmatch(r"V(\d+)", p.name))]
    return max(nums, default=0) + 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Copy the last commit into !releases/V<n>.")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    if _git("status", "--porcelain", "--untracked-files=no"):
        print("There are uncommitted changes; commit them first so the release matches git.", file=sys.stderr)
        return 1
    commit = _git("rev-parse", "--short", "HEAD")
    n = next_number()
    target = RELEASES / f"V{n}"
    print(f"Release V{n} (version {__version__}, commit {commit}) -> {target}")
    if args.dry_run:
        return 0

    data = subprocess.run(["git", "archive", "--format=tar", "HEAD"], cwd=PROJECT_ROOT,
                          check=True, capture_output=True).stdout
    target.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as tf:
        tf.extractall(target)
    (target / "RELEASE.txt").write_text(
        f"Guyanonymous Movie Manager\nRelease: V{n}\nVersion: {__version__}\n"
        f"Commit: {commit}\nCreated: {dt.datetime.now():%Y-%m-%d %H:%M}\n",
        encoding="utf-8",
    )
    try:
        _git("tag", f"V{n}", "HEAD")
    except subprocess.CalledProcessError:
        print(f"(git tag V{n} already exists; folder created anyway)", file=sys.stderr)
    print("Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
