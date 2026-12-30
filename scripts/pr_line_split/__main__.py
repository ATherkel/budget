# Copyright 2026 Therkel
"""Split a pull request's line counts into code, docstrings, tests and other.

Run as ``uv run python -m scripts.pr_line_split BASE HEAD``. The script reads
``git diff BASE...HEAD``, the range GitHub shows for a pull request, and prints
a Markdown table of added and deleted lines per row and file type, with a
footer naming the HEAD commit.

The file reads top to bottom:

1. Settings: the rows, the file types and the colours. Most changes go here.
   To count Rust as code, add ``".rs": ("Rust", "Code"),`` to ``FILE_TYPES``.
2. Running the script: ``main``.
3. Counting lines: which row and file type each changed line belongs to.
4. Reading git: the git calls and the diff parser.
5. Writing the table: the Markdown the PR comment shows.
"""

import ast
import re
import shutil
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

# 1. Settings ------------------------------------------------------------------

# The table's rows, top to bottom. Docstrings are split off Python code.
ROWS = ("Code", "Docstrings", "Tests", "Other")

# Every line of every file under this folder counts as Tests.
TESTS_FOLDER = "tests/"

# What each file extension is called in the table, and the row its lines count
# in outside the tests folder. An extension that isn't listed counts as Other,
# named by the extension itself, such as "csv".
FILE_TYPES = {
    ".css": ("CSS", "Code"),
    ".html": ("HTML", "Code"),
    ".js": ("JavaScript", "Code"),
    ".md": ("Markdown", "Other"),
    ".ps1": ("PowerShell", "Code"),
    ".psm1": ("PowerShell", "Code"),
    ".py": ("Python", "Code"),
    ".sh": ("Shell", "Code"),
    ".sql": ("SQL", "Code"),
    ".toml": ("TOML", "Other"),
    ".yaml": ("YAML", "Code"),
    ".yml": ("YAML", "Code"),
}

# GitHub colours numbers written as maths; it strips other styling.
ADDED_COLOUR = "green"
DELETED_COLOUR = "red"
MINUS = "\N{MINUS SIGN}"

# 2. Running the script --------------------------------------------------------

ARGUMENTS = ("BASE", "HEAD")


def main(argv: list[str]) -> int:
    """Print the line split table for ``git diff BASE...HEAD``."""
    if len(argv) != len(ARGUMENTS):
        sys.stderr.write(
            f"usage: python -m scripts.pr_line_split {' '.join(ARGUMENTS)}\n"
        )
        return 2
    base, head = argv
    try:
        comment = format_table(count_lines(base, head)) + footer(head)
    except subprocess.CalledProcessError as error:
        sys.stderr.write(error.stderr.decode("utf-8", "replace"))
        return 1
    except FileNotFoundError as error:
        sys.stderr.write(f"pr_line_split.py: {error}\n")
        return 1
    sys.stdout.write(comment)
    return 0


# 3. Counting lines ------------------------------------------------------------


@dataclass
class Tally:
    """Added and deleted line counts, keyed by row and file type."""

    added: Counter[tuple[str, str]] = field(default_factory=Counter)
    deleted: Counter[tuple[str, str]] = field(default_factory=Counter)

    def row(self, row: str) -> tuple[int, int]:
        """Return a row's added and deleted lines over all its file types."""
        added = sum(n for (name, _), n in self.added.items() if name == row)
        deleted = sum(n for (name, _), n in self.deleted.items() if name == row)
        return added, deleted

    def kinds(self, row: str) -> list[tuple[str, int, int]]:
        """Return a row's file types with their lines, the most changed first."""
        names = {kind for (name, kind) in [*self.added, *self.deleted] if name == row}
        found = [
            (kind, self.added[row, kind], self.deleted[row, kind]) for kind in names
        ]
        return sorted(found, key=lambda item: (-item[1] - item[2], item[0].casefold()))


def count_lines(base: str, head: str) -> Tally:
    """Count the added and deleted lines of ``base...head`` per row and file type.

    Added lines are judged against HEAD's version of a file, deleted lines
    against the version where HEAD branched off BASE.
    """
    tally = Tally()
    fork = merge_base(base, head)
    for change in parse_diff(diff(base, head)):
        tally.added += _count_side(change.new_path, head, change.added)
        tally.deleted += _count_side(change.old_path, fork, change.deleted)
    return tally


def _count_side(
    path: str | None, revision: str, numbers: list[int]
) -> Counter[tuple[str, str]]:
    """Count one side of a file's changed lines per row and file type."""
    if path is None or not numbers:
        return Counter()
    kind, row = _file_type(path)
    if row != "Code" or kind != "Python":
        return Counter({(row, kind): len(numbers)})
    docstrings = _docstring_lines(show(revision, path))
    in_docstrings = sum(1 for number in numbers if number in docstrings)
    return Counter(
        {
            ("Docstrings", kind): in_docstrings,
            ("Code", kind): len(numbers) - in_docstrings,
        }
    )


def _file_type(path: str) -> tuple[str, str]:
    """Return a file's type name and its row, judged by its path."""
    file = PurePosixPath(path)
    kind, row = FILE_TYPES.get(
        file.suffix, (file.suffix.removeprefix(".") or file.name, "Other")
    )
    if path.startswith(TESTS_FOLDER):
        row = "Tests"
    return kind, row


DOCUMENTED = ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef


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


# 4. Reading git ---------------------------------------------------------------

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


def merge_base(base: str, head: str) -> str:
    """Return the commit where HEAD branched off BASE."""
    return git("merge-base", "--end-of-options", base, head).decode().strip()


def diff(base: str, head: str) -> str:
    """Return ``git diff BASE...HEAD`` with no context lines."""
    output = git("diff", *DIFF_OPTIONS, "--end-of-options", f"{base}...{head}")
    return output.decode("utf-8", "replace")


def show(revision: str, path: str) -> bytes:
    """Return a file's contents at a revision."""
    return git("show", "--end-of-options", f"{revision}:{path}")


def short_sha(revision: str) -> str:
    """Return a revision's commit as a short SHA."""
    return git("rev-parse", "--short=7", "--end-of-options", revision).decode().strip()


def git(*args: str) -> bytes:
    """Return the raw output of a git command run in the current directory.

    Every caller puts ``--end-of-options`` before BASE and HEAD, so git reads
    them as revisions, never as options, whatever they start with.
    """
    # Pending owner approval: arguments come from this script and the BASE and
    # HEAD revisions, run without a shell, which the S603 rule checks.
    done = subprocess.run(  # noqa: S603
        [_git_executable(), "-c", "core.quotePath=false", *args],
        capture_output=True,
        check=True,
    )
    return done.stdout


def _git_executable() -> str:
    """Return the absolute path of the git on PATH, never one in this folder."""
    found = shutil.which("git")
    if found is None:
        message = "git is not on PATH"
        raise FileNotFoundError(message)
    return str(Path(found).resolve())


@dataclass
class FileChange:
    """The changed line numbers of one file in the diff."""

    old_path: str | None = None
    new_path: str | None = None
    added: list[int] = field(default_factory=list)
    deleted: list[int] = field(default_factory=list)


HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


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


# 5. Writing the table ---------------------------------------------------------


def format_table(tally: Tally) -> str:
    """Return the Markdown table of added and deleted lines per row."""
    total_added = sum(tally.added.values())
    total_deleted = sum(tally.deleted.values())
    changed = total_added + total_deleted
    lines = ["| Type | Share | Lines | File types |", "| --- | --- | --- | --- |"]
    for row in ROWS:
        added, deleted = tally.row(row)
        kinds = "<br>".join(
            f"{kind} {_lines_cell(kind_added, kind_deleted)}"
            for kind, kind_added, kind_deleted in tally.kinds(row)
        )
        share = _share(added + deleted, changed)
        lines.append(f"| {row} | {share} | {_lines_cell(added, deleted)} | {kinds} |")
    total = _lines_cell(total_added, total_deleted)
    lines.append(f"| **Total** | **100%** | **{total}** |  |")
    return "\n".join(lines) + "\n"


def footer(head: str) -> str:
    """Return a small line naming the commit the table is built from."""
    return f"\n<sub>Built from {short_sha(head)}</sub>\n"


def _lines_cell(added: int, deleted: int) -> str:
    """Return a Lines cell: a green ``+12``, `` / `` and a red minus ``3``."""
    plus = _coloured(ADDED_COLOUR, f"+{added}")
    minus = _coloured(DELETED_COLOUR, f"{MINUS}{deleted}")
    return f"{plus} / {minus}"


def _coloured(colour: str, text: str) -> str:
    """Return text that GitHub shows in a colour, written as maths."""
    return f"$\\color{{{colour}}}{{\\textsf{{{text}}}}}$"


def _share(changed: int, total: int) -> str:
    """Return ``changed`` as a whole percent of ``total`` changed lines."""
    return f"{round(100 * changed / total) if total else 0}%"


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
