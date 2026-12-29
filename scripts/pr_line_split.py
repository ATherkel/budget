# Copyright 2026 Therkel
"""Split a pull request's line counts into code, docstrings, tests and other."""

import sys


def main(argv: list[str]) -> int:
    """Print the line split table for ``git diff BASE...HEAD``."""
    del argv
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
