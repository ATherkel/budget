# Copyright 2026 Therkel
"""Split a pull request's line counts into code, docstrings, tests and other.

Run as ``uv run python scripts/pr_line_split.py BASE HEAD``. The script reads
``git diff BASE...HEAD``, the range GitHub shows for a pull request, and prints
a Markdown table with added and deleted lines per row.
"""

import ast
import re
import shutil
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

ARGUMENTS = ("BASE", "HEAD")
MINUS = "\N{MINUS SIGN}"
ROWS = ("Code", "Docstrings", "Tests", "Other")
DOCUMENTED = ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
# Fix every diff setting the parser relies on, whatever the caller's config.
DIFF_OPTIONS = (
    "-U0",
    "--inter-hunk-context=0",
    "--src-prefix=a/",
    "--dst-prefix=b/",
    "--no-relative",
    "--no-color",
    "--no-ext-diff",
    "--find-renames",
)
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass
class FileChange:
    """The changed line numbers of one file in the diff."""

    old_path: str | None = None
    new_path: str | None = None
    added: list[int] = field(default_factory=list)
    deleted: list[int] = field(default_factory=list)


def _git_executable() -> str:
    """Return the absolute path of the git on PATH, never one in this folder."""
    found = shutil.which("git")
    if found is None:
        message = "git is not on PATH"
        raise FileNotFoundError(message)
    return str(Path(found).resolve())


def git(*args: str) -> bytes:
    """Return the raw output of a git command run in the current directory."""
    # Pending owner approval: arguments come from this script and the BASE and
    # HEAD revisions, run without a shell, which the S603 rule checks.
    done = subprocess.run(  # noqa: S603
        [_git_executable(), "-c", "core.quotePath=false", *args],
        capture_output=True,
        check=True,
    )
    return done.stdout


def _path(header: str) -> str | None:
    """Return the path in a ``---`` or ``+++`` header, or None for /dev/null."""
    # Git ends the header with a tab when the path holds a space.
    name = header[4:].removesuffix("\t")
    if name == "/dev/null":
        return None
    return name[2:]


def _read_hunk(lines: list[str], start: int, change: FileChange) -> int:
    """Record one hunk's added and deleted line numbers; return the next index."""
    match = HUNK.match(lines[start])
    if match is None:
        return start + 1
    old_line, old_count = int(match[1]), int(match[2] or "1")
    new_line, new_count = int(match[3]), int(match[4] or "1")
    index = start + 1
    while (old_count or new_count) and index < len(lines):
        line = lines[index]
        if line.startswith("-"):
            change.deleted.append(old_line)
            old_line, old_count = old_line + 1, old_count - 1
        elif line.startswith("+"):
            change.added.append(new_line)
            new_line, new_count = new_line + 1, new_count - 1
        index += 1
    return index


def parse_diff(text: str) -> list[FileChange]:
    """Return the changed line numbers of every file in a ``-U0`` diff."""
    changes: list[FileChange] = []
    # Split on newlines only: a line may hold other line-break characters.
    lines = text.split("\n")
    index = 0
    while index < len(lines):
        line = lines[index]
        if line.startswith("diff --git "):
            changes.append(FileChange())
        elif changes and line.startswith("--- "):
            changes[-1].old_path = _path(line)
        elif changes and line.startswith("+++ "):
            changes[-1].new_path = _path(line)
        elif changes and line.startswith("@@ "):
            index = _read_hunk(lines, index, changes[-1])
            continue
        index += 1
    return changes


def _docstring_lines(source: bytes) -> set[int]:
    """Return the line numbers of the module, class and function docstrings.

    The source stays bytes so Python reads its byte order mark and encoding
    line itself. Source that does not parse has no docstrings, so all its lines
    are code.
    """
    lines: set[int] = set()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return lines
    for node in ast.walk(tree):
        if not isinstance(node, DOCUMENTED):
            continue
        first = node.body[0] if node.body else None
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            lines.update(range(first.lineno, (first.end_lineno or first.lineno) + 1))
    return lines


# A changed line's place in the table: its row and the type of its file.
Key = tuple[str, str]
FILE_TYPES = {
    ".css": "CSS",
    ".html": "HTML",
    ".js": "JavaScript",
    ".md": "Markdown",
    ".ps1": "PowerShell",
    ".psm1": "PowerShell",
    ".py": "Python",
    ".sh": "Shell",
    ".sql": "SQL",
    ".toml": "TOML",
    ".yaml": "YAML",
    ".yml": "YAML",
}
# Outside tests/, these file types are code; every other type is Other.
CODE_TYPES = {
    "CSS",
    "HTML",
    "JavaScript",
    "PowerShell",
    "Python",
    "Shell",
    "SQL",
    "YAML",
}


def _file_type(path: str) -> str:
    """Return the name of a file's type, from its extension."""
    suffix = PurePosixPath(path).suffix
    return FILE_TYPES.get(suffix, suffix.removeprefix(".") or PurePosixPath(path).name)


def _row(path: str, kind: str) -> str:
    """Return the row a file's lines count in, before docstrings are split off."""
    if path.startswith("tests/"):
        return "Tests"
    if kind in CODE_TYPES:
        return "Code"
    return "Other"


def _count(path: str | None, revision: str, numbers: list[int]) -> Counter[Key]:
    """Count one side of a file's changed lines per row and file type."""
    if path is None or not numbers:
        return Counter()
    kind = _file_type(path)
    row = _row(path, kind)
    if row != "Code" or kind != "Python":
        return Counter({(row, kind): len(numbers)})
    docstrings = _docstring_lines(git("show", "--end-of-options", f"{revision}:{path}"))
    in_docstrings = sum(1 for number in numbers if number in docstrings)
    return Counter(
        {
            ("Docstrings", kind): in_docstrings,
            ("Code", kind): len(numbers) - in_docstrings,
        }
    )


def split(base: str, head: str) -> dict[str, Counter[Key]]:
    """Count the added and deleted lines of ``base...head`` per row and file type.

    ``--end-of-options`` makes git read BASE and HEAD as revisions, never as
    options, whatever they start with.
    """
    counts = {"+": Counter[Key](), "-": Counter[Key]()}
    fork = git("merge-base", "--end-of-options", base, head).decode().strip()
    diff = git("diff", *DIFF_OPTIONS, "--end-of-options", f"{base}...{head}")
    for change in parse_diff(diff.decode("utf-8", "replace")):
        counts["+"] += _count(change.new_path, head, change.added)
        counts["-"] += _count(change.old_path, fork, change.deleted)
    return counts


def _coloured(colour: str, text: str) -> str:
    """Return text that GitHub shows in a colour, written as maths."""
    return f"$\\color{{{colour}}}{{\\textsf{{{text}}}}}$"


def _lines_cell(added: int, deleted: int) -> str:
    """Return a Lines cell: green ``+12``, then `` / `` and a red minus ``3``."""
    return (
        f"{_coloured('green', f'+{added}')} / {_coloured('red', f'{MINUS}{deleted}')}"
    )


def _share(changed: int, total: int) -> str:
    """Return ``changed`` as a whole percent of ``total`` changed lines."""
    return f"{round(100 * changed / total) if total else 0}%"


def _file_types_cell(row: str, counts: dict[str, Counter[Key]]) -> str:
    """Return a row's file types, the most changed lines first, one per line."""
    added, deleted = counts["+"], counts["-"]
    kinds = {kind for (name, kind) in [*added, *deleted] if name == row}
    ordered = sorted(
        kinds,
        key=lambda kind: (-added[row, kind] - deleted[row, kind], kind.casefold()),
    )
    return "<br>".join(
        f"{kind} {_lines_cell(added[row, kind], deleted[row, kind])}"
        for kind in ordered
    )


def footer(head: str) -> str:
    """Return a small line naming the commit the table is built from."""
    short = git("rev-parse", "--short=7", "--end-of-options", head).decode().strip()
    return f"\n<sub>Built from {short}</sub>\n"


def format_table(counts: dict[str, Counter[Key]]) -> str:
    """Return the Markdown table of added and deleted lines per row."""
    added = Counter[str]()
    deleted = Counter[str]()
    for (row, _), number in counts["+"].items():
        added[row] += number
    for (row, _), number in counts["-"].items():
        deleted[row] += number
    total = sum(added.values()) + sum(deleted.values())
    lines = ["| Type | Share | Lines | File types |", "| --- | --- | --- | --- |"]
    lines.extend(
        f"| {row} | {_share(added[row] + deleted[row], total)} "
        f"| {_lines_cell(added[row], deleted[row])} "
        f"| {_file_types_cell(row, counts)} |"
        for row in ROWS
    )
    lines_total = _lines_cell(sum(added.values()), sum(deleted.values()))
    lines.append(f"| **Total** | **100%** | **{lines_total}** |  |")
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    """Print the line split table for ``git diff BASE...HEAD``."""
    if len(argv) != len(ARGUMENTS):
        sys.stderr.write(f"usage: pr_line_split.py {' '.join(ARGUMENTS)}\n")
        return 2
    try:
        table = format_table(split(argv[0], argv[1])) + footer(argv[1])
    except subprocess.CalledProcessError as error:
        sys.stderr.write(error.stderr.decode("utf-8", "replace"))
        return 1
    except FileNotFoundError as error:
        sys.stderr.write(f"pr_line_split.py: {error}\n")
        return 1
    sys.stdout.write(table)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
