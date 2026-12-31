# Copyright 2026 Therkel
"""The PR line split script splits a diff's lines into code, docstrings and tests."""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.pr_line_split.settings import FileType, Row
from scripts.pr_line_split.table import fill

GIT = shutil.which("git") or "git"
# A branch named "head" clashes with HEAD on a case-insensitive file system,
# such as on Windows, where git then calls both names ambiguous.
HEAD_BRANCH = "pr-head"
# The repository ignores the caller's git config, such as signing or hooks.
ROOT = Path(__file__).resolve().parent.parent
# The script runs as `python -m scripts.pr_line_split` from the repository root.
ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "PYTHONPATH": str(ROOT),
}


class Repo:
    """A throwaway git repository with a base branch and a head branch."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.git("init", "--quiet", "--initial-branch=base")
        self.commit("start", {"start.txt": "start\n"})
        self.git("checkout", "--quiet", "-b", HEAD_BRANCH)

    def git(self, *args: str) -> str:
        done = subprocess.run(
            [GIT, "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
            cwd=self.root,
            env=ENV,
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout

    def commit(self, message: str, files: dict[str, str | None]) -> None:
        for name, text in files.items():
            path = self.root / name
            if text is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.git("add", "--all")
        self.git("commit", "--quiet", "-m", message)

    def advance_base(self) -> None:
        """Move the base branch to the current commit, as if it were merged."""
        self.git("branch", "--force", "base", "HEAD")

    def run(self, *args: str, diff: bytes = b"") -> subprocess.CompletedProcess[str]:
        """Run the script with arguments, feeding it a diff on stdin."""
        done = subprocess.run(
            [sys.executable, "-m", "scripts.pr_line_split", *args],
            cwd=self.root,
            env=ENV,
            input=diff,
            capture_output=True,
            check=False,
        )
        # The script writes the table as bytes, so stdout is kept as written.
        # Its messages go through text-mode stderr, which ends lines in CRLF
        # on Windows.
        return subprocess.CompletedProcess(
            done.args,
            done.returncode,
            done.stdout.decode("utf-8"),
            done.stderr.decode("utf-8").replace(os.linesep, "\n"),
        )

    def comment(self, sha: str = "") -> subprocess.CompletedProcess[str]:
        """Pipe ``git diff`` of base...pr-head into the script, as the workflow does.

        The footer names ``sha``, or head's own commit when it is empty.
        """
        diff = subprocess.run(
            [GIT, *DIFF_COMMAND],
            cwd=self.root,
            env=ENV,
            capture_output=True,
            check=True,
        ).stdout
        return self.run(sha or self.git("rev-parse", HEAD_BRANCH).strip(), diff=diff)

    def split(self) -> dict[str, tuple[int, int]]:
        """Run the script on base...pr-head and read its table rows."""
        done = self.comment()
        assert done.returncode == 0, done.stderr
        return {name: _lines(cells[1]) for name, cells in _rows(done.stdout).items()}


# The command the workflow pipes into the script.
PR_RANGE = f"base...{HEAD_BRANCH}"
DIFF_COMMAND = ("diff", "-U999999", "--find-renames", PR_RANGE)


# A Lines cell reads "+N / <minus sign>N"; colour markup may wrap each number.
LINES = re.compile(r"\+(\d+)\D*?\N{MINUS SIGN}(\d+)")


# GitHub shows a number in colour when it is written as coloured maths.
COLOURED = re.compile(r"\$\\color\{\w+\}\{\\textsf\{([^}]*)\}\}\$")


def _rows(table: str) -> dict[str, list[str]]:
    """Return the cells after the Type cell of every row, keyed by its Type."""
    rows = {}
    for line in table.splitlines():
        plain = COLOURED.sub(r"\1", line)
        cells = [cell.strip() for cell in plain.strip().strip("|").split("|")]
        if len(cells) == len(HEADER) and LINES.search(cells[2]):
            rows[cells[0].strip("*")] = cells[1:]
    return rows


def _lines(cell: str) -> tuple[int, int]:
    """Return the added and deleted line counts in a Lines cell."""
    match = LINES.search(cell)
    assert match is not None, cell
    return int(match[1]), int(match[2])


HEADER = ("Type", "Share", "Lines", "File types")


def test_the_table_has_type_share_lines_and_file_type_columns(repo: Repo) -> None:
    repo.commit("notes", {"notes.md": "one\n"})

    done = repo.comment()

    lines = done.stdout.splitlines()
    assert lines[0] == "| Type | Share | Lines | File types |"
    assert lines[1] == "| --- | --- | --- | --- |"
    rows = _rows(done.stdout)
    assert list(rows) == ["Code", "Docstrings", "Tests", "Other", "Total"]
    assert rows["Other"][1] == "+1 / \N{MINUS SIGN}0"
    assert rows["Total"][1] == "**+1 / \N{MINUS SIGN}0**"


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    return Repo(tmp_path)


def test_a_markdown_file_counts_as_other(repo: Repo) -> None:
    repo.commit("notes", {"notes.md": "# Notes\n\nOne\nTwo\n"})

    rows = repo.split()

    assert rows.get("Other") == (4, 0)
    assert rows.get("Code") == (0, 0)
    assert rows.get("Total") == (4, 0)


def test_every_line_under_tests_counts_as_tests(repo: Repo) -> None:
    repo.commit(
        "test",
        {
            "tests/test_thing.py": (
                '"""Tests for the thing."""\n'
                "\n"
                "# Check the thing.\n"
                "def test_thing() -> None:\n"
                '    """The thing works."""\n'
                "    assert True\n"
            ),
            "tests/fixture.md": "fixture\n",
        },
    )

    rows = repo.split()

    assert rows.get("Tests") == (7, 0)
    assert rows.get("Other") == (0, 0)
    assert rows.get("Docstrings") == (0, 0)
    assert rows.get("Total") == (7, 0)


def test_comments_and_blank_lines_in_source_count_as_code(repo: Repo) -> None:
    repo.commit(
        "code",
        {
            "src/thing.py": (
                "# A comment.\n"
                "import os\n"
                "\n"
                "\n"
                "def thing() -> str:\n"
                "    # Another comment.\n"
                "    return os.sep\n"
            ),
        },
    )

    rows = repo.split()

    assert rows.get("Code") == (7, 0)
    assert rows.get("Other") == (0, 0)
    assert rows.get("Total") == (7, 0)


def _function_with_docstring(docstring_lines: list[str]) -> str:
    """Return a function whose docstring spans the given lines and a 3-line body."""
    docstring = "".join(f"    {line}\n" if line else "\n" for line in docstring_lines)
    return (
        f"def total(first: int, second: int) -> int:\n{docstring}"
        "    first += 1\n"
        "    second += 1\n"
        "    return first + second\n"
    )


TEN_LINE_DOCSTRING = [
    '"""Add two numbers.',
    "",
    "Args:",
    "    first: The first number.",
    "    second: The second number.",
    "",
    "Returns:",
    "    The sum of both numbers.",
    "",
    '"""',
]


def test_a_function_docstring_counts_as_docstrings(repo: Repo) -> None:
    repo.commit(
        "function",
        {"src/total.py": _function_with_docstring(TEN_LINE_DOCSTRING)},
    )

    rows = repo.split()

    assert rows.get("Docstrings") == (10, 0)
    assert rows.get("Code") == (4, 0)
    assert rows.get("Total") == (14, 0)


def test_module_and_class_docstrings_count_as_docstrings(repo: Repo) -> None:
    repo.commit(
        "module",
        {
            "src/shapes.py": (
                '"""Shapes.\n'
                "\n"
                "Each shape knows its area.\n"
                '"""\n'
                "\n"
                "\n"
                "class Square:\n"
                '    """A square.\n'
                "\n"
                "    Its sides are equal.\n"
                '    """\n'
                "\n"
                '    side = """\n'
                "    not a docstring\n"
                '    """\n'
                '    """An attribute docstring counts as code."""\n'
            ),
        },
    )

    rows = repo.split()

    assert rows.get("Docstrings") == (8, 0)
    assert rows.get("Code") == (8, 0)
    assert rows.get("Total") == (16, 0)


def test_a_deleted_docstring_counts_as_deleted_docstrings(repo: Repo) -> None:
    repo.commit(
        "function",
        {"src/total.py": _function_with_docstring(TEN_LINE_DOCSTRING)},
    )
    repo.advance_base()
    repo.commit("drop docstring", {"src/total.py": _function_with_docstring([])})

    rows = repo.split()

    assert rows.get("Docstrings") == (0, 10)
    assert rows.get("Code") == (0, 0)
    assert rows.get("Total") == (0, 10)


def test_a_python_file_that_does_not_parse_counts_as_code(repo: Repo) -> None:
    repo.commit(
        "broken",
        {"src/broken.py": 'def broken(:\n    """Never parsed."""\n    return\n'},
    )

    rows = repo.split()

    assert rows.get("Code") == (3, 0)
    assert rows.get("Docstrings") == (0, 0)
    assert rows.get("Total") == (3, 0)


def test_a_python_file_with_a_space_in_its_name_is_split(repo: Repo) -> None:
    repo.commit(
        "spaced",
        {"src/my total.py": _function_with_docstring(TEN_LINE_DOCSTRING)},
    )

    rows = repo.split()

    assert rows.get("Docstrings") == (10, 0)
    assert rows.get("Code") == (4, 0)
    assert rows.get("Other") == (0, 0)


def test_one_edited_docstring_line_counts_once_each_way(repo: Repo) -> None:
    repo.commit(
        "function",
        {"src/total.py": _function_with_docstring(TEN_LINE_DOCSTRING)},
    )
    repo.advance_base()
    edited = [
        line.replace("first number", "number to add") for line in TEN_LINE_DOCSTRING
    ]
    repo.commit("edit docstring", {"src/total.py": _function_with_docstring(edited)})

    rows = repo.split()

    assert rows.get("Docstrings") == (1, 1)
    assert rows.get("Code") == (0, 0)


def test_workflows_templates_styles_and_scripts_count_as_code(repo: Repo) -> None:
    repo.commit(
        "files",
        {
            ".github/workflows/ci.yml": "on: push\njobs: {}\n",
            "src/config.yaml": "a: 1\n",
            "src/page.html": "<p></p>\n",
            "src/page.css": "p {}\n",
            "src/app.js": "let a;\n",
            "src/query.sql": "select 1;\n",
            "src/run.sh": "true\n",
            "src/run.ps1": "exit 0\n",
            "src/module.psm1": "exit 0\n",
            "data.csv": "a,b\n1,2\n",
            "uv.lock": "lock\n",
            "pyproject.toml": "[tool]\n",
            "tests/data.yml": "a: 1\n",
        },
    )

    done = repo.comment()

    rows = _rows(done.stdout)
    assert _lines(rows["Code"][1]) == (10, 0)
    code_types = [
        "YAML +3 / \N{MINUS SIGN}0",
        "PowerShell +2 / \N{MINUS SIGN}0",
        "CSS +1 / \N{MINUS SIGN}0",
        "HTML +1 / \N{MINUS SIGN}0",
        "JavaScript +1 / \N{MINUS SIGN}0",
        "Shell +1 / \N{MINUS SIGN}0",
        "SQL +1 / \N{MINUS SIGN}0",
    ]
    assert rows["Code"][2] == "<br>".join(code_types)
    other_types = ["csv +2 / \N{MINUS SIGN}0", "lock +1 / \N{MINUS SIGN}0"]
    other_types.append("TOML +1 / \N{MINUS SIGN}0")
    assert rows["Other"][2] == "<br>".join(other_types)
    assert rows["Tests"][2] == "YAML +1 / \N{MINUS SIGN}0"


def test_the_total_matches_the_pull_request_diff(repo: Repo) -> None:
    repo.commit(
        "start",
        {"src/old.py": "one = 1\ntwo = 2\nthree = 3\nfour = 4\n", "notes.md": "a\n"},
    )
    repo.advance_base()
    repo.commit(
        "head",
        {
            "src/old.py": None,
            "src/new.py": "one = 1\ntwo = 2\nthree = 3\nfour = 4\nfive = 5\n",
            "notes.md": "b",
            "tests/test_x.py": "def test_x() -> None:\n    pass\n",
        },
    )
    repo.git("checkout", "--quiet", "base")
    repo.commit("base moves on", {"later.md": "not in the pull request\n"})
    repo.git("checkout", "--quiet", HEAD_BRANCH)

    rows = repo.split()

    numstat = repo.git("diff", "--numstat", PR_RANGE).splitlines()
    added = sum(int(line.split("\t")[0]) for line in numstat)
    deleted = sum(int(line.split("\t")[1]) for line in numstat)
    assert rows.get("Total") == (added, deleted)
    assert rows.get("Total") == (4, 1)


def test_a_line_separator_inside_a_line_does_not_split_it(repo: Repo) -> None:
    repo.commit("start", {"notes.txt": "one\ntwo\n"})
    repo.advance_base()
    repo.commit("edit", {"notes.txt": "one\u2028-a\u2028+b\nthree\n"})

    rows = repo.split()

    assert rows.get("Total") == (2, 2)


def test_a_byte_order_mark_does_not_hide_docstrings(repo: Repo) -> None:
    repo.commit(
        "marked",
        {"src/total.py": "\ufeff" + _function_with_docstring(TEN_LINE_DOCSTRING)},
    )

    rows = repo.split()

    assert rows.get("Docstrings") == (10, 0)
    assert rows.get("Code") == (4, 0)


def test_the_callers_rename_setting_does_not_change_the_split(
    repo: Repo,
) -> None:
    repo.commit(
        "start",
        {
            "src/old.py": "one = 1\ntwo = 2\nthree = 3\n",
        },
    )
    repo.advance_base()
    repo.commit(
        "rename",
        {
            "src/old.py": None,
            "src/new.py": "one = 1\ntwo = 2\nthree = 3\nfour = 4\n",
        },
    )
    repo.git("config", "diff.renames", "false")

    rows = repo.split()

    assert rows.get("Code") == (1, 0)


def test_a_missing_head_sha_prints_the_usage(repo: Repo) -> None:
    done = repo.run()

    assert done.returncode == 2
    assert "HEAD_SHA" in done.stderr


def test_a_binary_file_counts_no_lines(repo: Repo) -> None:
    (repo.root / "logo.png").write_bytes(b"\x89PNG\x00\x01\x02")
    repo.commit("logo", {})

    rows = repo.split()

    assert rows.get("Total") == (0, 0)


def test_a_file_renamed_into_tests_counts_as_tests(repo: Repo) -> None:
    repo.commit("start", {"src/check.py": "one = 1\ntwo = 2\nthree = 3\n"})
    repo.advance_base()
    repo.commit(
        "move",
        {
            "src/check.py": None,
            "tests/check.py": "one = 1\ntwo = 2\nthree = 3\nx = 4\n",
        },
    )

    rows = repo.split()

    assert rows.get("Tests") == (1, 0)
    assert rows.get("Code") == (0, 0)


def test_each_share_is_its_added_and_deleted_lines_out_of_all(repo: Repo) -> None:
    repo.commit("start", {"notes.md": "a\n"})
    repo.advance_base()
    repo.commit(
        "change",
        {
            "notes.md": "b\n",
            "src/three.py": "one = 1\ntwo = 2\nthree = 3\n",
            "tests/six.py": "a = 1\nb = 2\nc = 3\nd = 4\ne = 5\nf = 6\n",
        },
    )

    done = repo.comment()

    shares = {name: cells[0] for name, cells in _rows(done.stdout).items()}
    assert shares == {
        "Code": "27%",
        "Docstrings": "0%",
        "Tests": "55%",
        "Other": "18%",
        "Total": "**100%**",
    }


def test_rounded_shares_add_up_to_100_percent(repo: Repo) -> None:
    # 5, 3, 5 and 5 of 18 lines round to 28 + 17 + 28 + 28 = 101. The largest
    # remainders get the spare points, so Docstrings' 16.7 rounds down.
    repo.commit(
        "change",
        {
            "src/code.py": "a = 1\nb = 2\nc = 3\nd = 4\ne = 5\n",
            "src/doc.py": '"""One.\n\nTwo."""\n',
            "tests/test_a.py": "a = 1\nb = 2\nc = 3\nd = 4\ne = 5\n",
            "notes.md": "a\nb\nc\nd\ne\n",
        },
    )

    done = repo.comment()

    shares = {name: cells[0] for name, cells in _rows(done.stdout).items()}
    assert shares == {
        "Code": "28%",
        "Docstrings": "16%",
        "Tests": "28%",
        "Other": "28%",
        "Total": "**100%**",
    }


def test_a_table_with_no_changed_lines_shows_0_percent(repo: Repo) -> None:
    (repo.root / "logo.png").write_bytes(b"\x89PNG\x00\x01\x02")
    repo.commit("logo", {})

    done = repo.comment()

    shares = {name: cells[0] for name, cells in _rows(done.stdout).items()}
    assert shares == {
        "Code": "0%",
        "Docstrings": "0%",
        "Tests": "0%",
        "Other": "0%",
        "Total": "**0%**",
    }


def test_each_row_lists_its_file_types_with_the_most_changed_first(
    repo: Repo,
) -> None:
    repo.commit("start", {"notes.md": "a\n", "pyproject.toml": "x\ny\nz\n"})
    repo.advance_base()
    repo.commit(
        "change",
        {
            "notes.md": "a\nb\nc\n",
            "pyproject.toml": "q\n",
            "src/three.py": '"""Three."""\none = 1\ntwo = 2\nthree = 3\n',
            "tests/two.py": "a = 1\nb = 2\n",
        },
    )

    done = repo.comment()

    types = {name: cells[2] for name, cells in _rows(done.stdout).items()}
    assert types == {
        "Code": "Python +3 / \N{MINUS SIGN}0",
        "Docstrings": "Python +1 / \N{MINUS SIGN}0",
        "Tests": "Python +2 / \N{MINUS SIGN}0",
        "Other": (
            "TOML +1 / \N{MINUS SIGN}3<br>Markdown, not README +2 / \N{MINUS SIGN}0"
        ),
        "Total": "",
    }


def test_a_small_footer_names_the_commit_the_table_is_built_from(
    repo: Repo,
) -> None:
    repo.commit("notes", {"notes.md": "one\n"})
    short = repo.git("rev-parse", "--short=7", HEAD_BRANCH).strip()
    repo.git("checkout", "--quiet", "base")

    done = repo.comment()

    lines = done.stdout.splitlines()
    assert lines[-2:] == ["", f"<sub>Built from {short}</sub>"]
    assert lines[-3].startswith("| **Total** |")


def test_added_counts_are_green_and_deleted_counts_red(repo: Repo) -> None:
    repo.commit("start", {"notes.md": "a\n"})
    repo.advance_base()
    repo.commit("edit", {"notes.md": "b\nc\n"})

    done = repo.comment()

    green = r"$\color{green}{\textsf{+2}}$"
    red = "$\\color{red}{\\textsf{\N{MINUS SIGN}1}}$"
    coloured = f"{green} / {red}"
    zero = (
        r"$\color{green}{\textsf{+0}}$ / " + "$\\color{red}{\\textsf{\N{MINUS SIGN}0}}$"
    )
    lines = done.stdout.splitlines()
    assert f"| Code | 0% | {zero} |  |" in lines
    assert f"| Other | 100% | {coloured} | Markdown, not README {coloured} |" in lines
    assert f"| **Total** | **100%** | **{coloured}** |  |" in lines


@pytest.mark.parametrize("edited", [[1, 18], [10]], ids=["two hunks", "one hunk"])
def test_a_diff_without_full_context_is_refused(repo: Repo, edited: list[int]) -> None:
    lines = [f"line_{number} = {number}\n" for number in range(20)]
    repo.commit("start", {"src/long.py": "".join(lines)})
    repo.advance_base()
    for number in edited:
        lines[number] = f"line_{number} = 'changed'\n"
    repo.commit("edit", {"src/long.py": "".join(lines)})
    plain = repo.git("diff", PR_RANGE).encode()

    done = repo.run(repo.git("rev-parse", HEAD_BRANCH).strip(), diff=plain)

    assert done.returncode == 1, done.stderr
    assert "full context" in done.stderr
    assert "-U999999" in done.stderr
    assert done.stdout == ""


def test_a_short_partial_diff_near_the_top_is_not_caught(repo: Repo) -> None:
    # Known gap: a diff with less context whose only hunk starts at line 1
    # looks like full context. The docstring's end is cut off, so it counts
    # as Code. The workflow always passes -U999999, so CI isn't affected.
    lines = ['"""Module.\n', *[f"Line {number}.\n" for number in range(10)]]
    repo.commit("start", {"src/a.py": "".join([*lines, '"""\n'])})
    repo.advance_base()
    lines[0] = '"""Module docs.\n'
    repo.commit("edit", {"src/a.py": "".join([*lines, '"""\n'])})
    plain = repo.git("diff", PR_RANGE).encode()

    done = repo.run(repo.git("rev-parse", HEAD_BRANCH).strip(), diff=plain)

    assert done.returncode == 0, done.stderr
    rows = _rows(done.stdout)
    assert _lines(rows["Code"][1]) == (1, 1)
    assert _lines(rows["Docstrings"][1]) == (0, 0)


def test_a_diff_without_a_and_b_prefixes_is_refused(repo: Repo) -> None:
    repo.commit("start", {"src/a.py": "a = 1\n"})
    repo.advance_base()
    repo.commit("edit", {"src/a.py": "a = 2\n", "src/new.py": "b = 1\n"})
    bare = repo.git("-c", "diff.noprefix=true", *DIFF_COMMAND).encode()

    done = repo.run(repo.git("rev-parse", HEAD_BRANCH).strip(), diff=bare)

    assert done.returncode == 1, done.stderr
    assert "diff.noprefix" in done.stderr
    assert "--src-prefix=a/ --dst-prefix=b/" in done.stderr
    assert done.stdout == ""


def test_a_quoted_path_keeps_its_file_type(repo: Repo) -> None:
    # Git quotes a path with non-ASCII characters: "b/src/caf\303\251.py".
    repo.commit("add", {"src/café.py": "a = 1\n"})

    rows = _rows(repo.comment().stdout)

    assert rows["Code"][2] == "Python +1 / \N{MINUS SIGN}0"


def test_an_unlisted_file_is_named_by_its_last_extension_or_its_name(
    repo: Repo,
) -> None:
    repo.commit(
        "files",
        {
            ".gitignore": "a\nb\nc\nd\n",
            "archive.tar.gz": "a\nb\nc\n",
            "uv.lock": "a\nb\n",
            "Makefile": "a\n",
        },
    )

    rows = _rows(repo.comment().stdout)

    other_types = [
        ".gitignore +4 / \N{MINUS SIGN}0",
        "gz +3 / \N{MINUS SIGN}0",
        "lock +2 / \N{MINUS SIGN}0",
        "Makefile +1 / \N{MINUS SIGN}0",
    ]
    assert rows["Other"][2] == "<br>".join(other_types)


def test_an_empty_diff_stops_with_an_error(repo: Repo) -> None:
    done = repo.run("0" * 40, diff=b"")

    assert done.returncode == 1
    assert done.stderr == "pr_line_split: no diff on stdin. Did git fail?\n"
    assert done.stdout == ""


def test_a_file_type_cannot_be_given_the_tests_row() -> None:
    with pytest.raises(ValueError, match="tests folder"):
        FileType(".py", "Python", Row.TESTS)


README = ROOT / "scripts" / "pr_line_split" / "README.md"
EXAMPLE = re.compile(r"<!-- example start -->\n(.*?)<!-- example end -->", re.DOTALL)
EXAMPLE_SHA = "0cad3869204d2ca7d4ffdd229f78d428a2af2c9a"


def _unquoted(block: str) -> str:
    """Return a README example without its quote marks, as the script prints it.

    Each line must be quoted, so the example reads as a quote in the README.
    """
    lines = block.splitlines(keepends=True)
    assert all(line.startswith(">") for line in lines), "the example isn't quoted"
    return "".join(line.removeprefix(">").removeprefix(" ") for line in lines)


def test_the_readme_example_is_the_scripts_output(repo: Repo) -> None:
    repo.commit(
        "start",
        {
            "notes.md": "# Notes\n\nOld line\n",
            "src/app.py": "def total(a: int, b: int) -> int:\n    return a + b\n",
        },
    )
    repo.advance_base()
    repo.commit(
        "change",
        {
            ".github/workflows/ci.yml": "on: push\njobs:\n  test:\n    runs-on: x\n",
            "notes.md": "# Notes\n\nNew line\nAnother line\n",
            "src/app.py": (
                "def total(a: int, b: int) -> int:\n"
                '    """Add two numbers.\n'
                "\n"
                "    Returns:\n"
                "        The sum.\n"
                '    """\n'
                "    # Integers only.\n"
                "    return a + b\n"
            ),
            "tests/test_app.py": (
                "from app import total\n\n\n"
                "def test_total() -> None:\n"
                "    assert total(1, 2) == 3\n"
            ),
        },
    )

    done = repo.comment(EXAMPLE_SHA)

    assert done.returncode == 0, done.stderr
    shown = EXAMPLE.search(README.read_text(encoding="utf-8"))
    assert shown is not None, "the README has no <!-- example start --> block"
    assert _unquoted(shown[1]) == done.stdout


def test_a_misspelled_placeholder_stops_with_an_error() -> None:
    with pytest.raises(KeyError, match=r"\bline\b"):
        fill("<row> | <line>", row="Code", lines="+1 / -0")


def test_html_tags_in_a_template_stay_as_they_are() -> None:
    assert fill("<sub><sha></sub><br>", sha="abc") == "<sub>abc</sub><br>"


def test_the_table_is_written_as_utf8_whatever_the_console_uses(repo: Repo) -> None:
    repo.commit("start", {"a.py": "a = 1\n"})
    repo.advance_base()
    repo.commit("change", {"a.py": "a = 2\n"})
    diff = repo.git(*DIFF_COMMAND).encode("utf-8")

    # Windows writes redirected output in its code page, such as cp1252.
    done = subprocess.run(
        [sys.executable, "-m", "scripts.pr_line_split", "0" * 40],
        cwd=repo.root,
        env={**ENV, "PYTHONIOENCODING": "cp1252"},
        input=diff,
        capture_output=True,
        check=False,
    )

    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    assert "\N{MINUS SIGN}1" in done.stdout.decode("utf-8")
    # Only Windows writes CRLF, so this line can fail only there.
    assert b"\r\n" not in done.stdout


def test_extensions_ignore_case(repo: Repo) -> None:
    repo.commit(
        "files",
        {
            "README.MD": "# Title\n",
            ".github/workflows/ci.YML": "on: push\njobs: {}\n",
            "data.CSV": "a,b\n",
            "more.csv": "c,d\ne,f\n",
            "Makefile": "all:\n",
        },
    )

    done = repo.comment()

    rows = _rows(done.stdout)
    assert rows["Code"][2] == "YAML +2 / \N{MINUS SIGN}0"
    other_types = [
        "csv +3 / \N{MINUS SIGN}0",
        "Makefile +1 / \N{MINUS SIGN}0",
        "README +1 / \N{MINUS SIGN}0",
    ]
    assert rows["Other"][2] == "<br>".join(other_types)


def test_a_listed_file_name_comes_before_its_extension(repo: Repo) -> None:
    repo.commit(
        "files",
        {
            "README.md": "# Title\n\nText\n",
            "scripts/tool/readme.MD": "# Tool\n",
            "docs/guide.md": "# Guide\n\nStep 1\n",
            "tests/README.md": "# Tests\n",
        },
    )

    done = repo.comment()

    rows = _rows(done.stdout)
    other_types = [
        "README +4 / \N{MINUS SIGN}0",
        "Markdown, not README +3 / \N{MINUS SIGN}0",
    ]
    assert rows["Other"][2] == "<br>".join(other_types)
    assert rows["Tests"][2] == "README +1 / \N{MINUS SIGN}0"


# A stacked PR's own range: from the PR below it, named "lower", to its head.
LOWER_RANGE = f"lower...{HEAD_BRANCH}"


def _full_diff(repo: Repo, commits: str) -> bytes:
    """Return the full-context diff of a three-dot range, as the workflow runs it."""
    return subprocess.run(
        [GIT, *DIFF_COMMAND[:-1], commits],
        cwd=repo.root,
        env=ENV,
        capture_output=True,
        check=True,
    ).stdout


def test_a_stacked_pr_also_shows_the_whole_stack_folded(repo: Repo) -> None:
    repo.commit("lower PR", {"src/lower.py": "a = 1\nb = 2\n"})
    repo.git("branch", "lower", HEAD_BRANCH)
    repo.commit("this PR", {"notes.md": "one\n"})
    stack = repo.root / "stack.diff"
    stack.write_bytes(_full_diff(repo, PR_RANGE))
    head = repo.git("rev-parse", HEAD_BRANCH).strip()

    done = repo.run(
        head, "--stack", "main", str(stack), diff=_full_diff(repo, LOWER_RANGE)
    )

    assert done.returncode == 0, done.stderr
    this_pr, folded = done.stdout.split("<details>\n")
    assert this_pr.startswith("**This PR**\n\n| Type |")
    assert this_pr.endswith("|  |\n\n")
    assert _lines(_rows(this_pr)["Total"][1]) == (1, 0)
    assert _lines(_rows(this_pr)["Code"][1]) == (0, 0)
    summary = (
        "<summary>Whole stack up to here, against main: "
        r"$\color{green}{\textsf{+3}}$ / "
        "$\\color{red}{\\textsf{\N{MINUS SIGN}0}}$, 67% code</summary>\n\n| Type |"
    )
    assert folded.startswith(summary)
    assert _lines(_rows(folded)["Total"][1]) == (3, 0)
    assert _lines(_rows(folded)["Code"][1]) == (2, 0)
    assert folded.endswith(f"|  |\n\n</details>\n\n<sub>Built from {head[:7]}</sub>\n")
    assert done.stdout.count("Built from") == 1


def test_a_pr_that_undoes_the_one_below_shows_a_stack_of_zeros(repo: Repo) -> None:
    repo.commit("lower PR", {"notes.md": "one\ntwo\n"})
    repo.git("branch", "lower", HEAD_BRANCH)
    repo.commit("this PR", {"notes.md": None})
    stack = repo.root / "stack.diff"
    stack.write_bytes(_full_diff(repo, PR_RANGE))
    head = repo.git("rev-parse", HEAD_BRANCH).strip()

    done = repo.run(
        head, "--stack", "main", str(stack), diff=_full_diff(repo, LOWER_RANGE)
    )

    assert done.returncode == 0, done.stderr
    this_pr, folded = done.stdout.split("<details>\n")
    assert _lines(_rows(this_pr)["Total"][1]) == (0, 2)
    summary = (
        "<summary>Whole stack up to here, against main: "
        r"$\color{green}{\textsf{+0}}$ / "
        "$\\color{red}{\\textsf{\N{MINUS SIGN}0}}$, 0% code</summary>\n\n| Type |"
    )
    assert folded.startswith(summary)
    assert _lines(_rows(folded)["Total"][1]) == (0, 0)


@pytest.mark.parametrize("stack_file", ["missing", "a folder"])
def test_a_missing_or_unreadable_stack_diff_stops_with_an_error(
    repo: Repo, stack_file: str
) -> None:
    repo.commit("this PR", {"notes.md": "one\n"})
    # Untracked in the repository, so no test sees another test's file.
    stack = repo.root / "stack.diff"
    if stack_file == "a folder":
        stack.mkdir()
    head = repo.git("rev-parse", HEAD_BRANCH).strip()

    done = repo.run(
        head, "--stack", "main", str(stack), diff=_full_diff(repo, PR_RANGE)
    )

    assert done.returncode == 1, done.stderr
    assert done.stderr.startswith(f"pr_line_split: no stack diff in {stack}.")
    assert "Traceback" not in done.stderr
    assert done.stdout == ""


@pytest.mark.parametrize(
    "extra",
    [["--stack", "main"], ["--stak", "main", "stack.diff"], ["main", "stack.diff"]],
    ids=["no file", "misspelled", "no option"],
)
def test_wrong_stack_arguments_print_the_usage(repo: Repo, extra: list[str]) -> None:
    done = repo.run("0" * 40, *extra)

    assert done.returncode == 2
    assert "--stack DEFAULT_BRANCH STACK_DIFF_FILE" in done.stderr
    assert done.stdout == ""


def test_a_stack_diff_without_full_context_is_refused_by_its_file(
    repo: Repo,
) -> None:
    lines = [f"line_{number} = {number}\n" for number in range(20)]
    repo.commit("lower PR", {"src/long.py": "".join(lines)})
    repo.git("branch", "lower", HEAD_BRANCH)
    lines[1] = "line_1 = 'changed'\n"
    lines[18] = "line_18 = 'changed'\n"
    repo.commit("this PR", {"src/long.py": "".join(lines)})
    stack = repo.root / "stack.diff"
    # Two hunks of a default diff: visibly not full context.
    stack.write_bytes(repo.git("diff", LOWER_RANGE).encode())
    head = repo.git("rev-parse", HEAD_BRANCH).strip()

    done = repo.run(
        head, "--stack", "main", str(stack), diff=_full_diff(repo, PR_RANGE)
    )

    assert done.returncode == 1, done.stderr
    assert done.stderr.startswith(
        f"pr_line_split: src/long.py isn't shown in full context in {stack}."
    )
    assert done.stdout == ""


def test_a_stack_diff_without_a_and_b_prefixes_is_refused_by_its_file(
    repo: Repo,
) -> None:
    repo.commit("this PR", {"src/a.py": "a = 1\n"})
    stack = repo.root / "stack.diff"
    stack.write_bytes(
        repo.git("-c", "diff.noprefix=true", *DIFF_COMMAND[:-1], PR_RANGE).encode()
    )
    head = repo.git("rev-parse", HEAD_BRANCH).strip()

    done = repo.run(
        head, "--stack", "main", str(stack), diff=_full_diff(repo, PR_RANGE)
    )

    assert done.returncode == 1, done.stderr
    assert done.stderr.startswith(
        f"pr_line_split: +++ src/a.py has no a/ or b/ prefix in {stack}."
    )
    assert "--src-prefix=a/ --dst-prefix=b/" in done.stderr
    assert done.stdout == ""


STACK_EXAMPLE = re.compile(
    r"<!-- stack example start -->\n(.*?)<!-- stack example end -->", re.DOTALL
)


def test_the_readme_stack_example_is_the_scripts_output(repo: Repo) -> None:
    repo.commit("main", {"notes.md": "# Notes\n\nOld line\n"})
    repo.git("branch", "--force", "base", HEAD_BRANCH)
    repo.commit(
        "lower PR",
        {
            "src/app.py": (
                "def total(a: int, b: int) -> int:\n"
                '    """Add two numbers."""\n'
                "    return a + b\n"
            ),
            "tests/test_app.py": (
                "from app import total\n\n\n"
                "def test_total() -> None:\n"
                "    assert total(1, 2) == 3\n"
            ),
        },
    )
    repo.git("branch", "lower", HEAD_BRANCH)
    repo.commit("this PR", {"notes.md": "# Notes\n\nNew line\nHow to add numbers.\n"})
    stack = repo.root / "stack.diff"
    stack.write_bytes(_full_diff(repo, PR_RANGE))

    done = repo.run(
        EXAMPLE_SHA,
        "--stack",
        "main",
        str(stack),
        diff=_full_diff(repo, LOWER_RANGE),
    )

    assert done.returncode == 0, done.stderr
    shown = STACK_EXAMPLE.search(README.read_text(encoding="utf-8"))
    assert shown is not None, "the README has no <!-- stack example start --> block"
    assert _unquoted(shown[1]) == done.stdout
