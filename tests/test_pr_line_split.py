# Copyright 2026 Therkel
"""The PR line split script splits a diff's lines into code, docstrings and tests."""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

GIT = shutil.which("git") or "git"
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
        self.git("checkout", "--quiet", "-b", "head")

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

    def run(
        self, *args: str, folder: str = "", env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        """Run the script with arguments from a folder of the repository."""
        return subprocess.run(
            [sys.executable, "-m", "scripts.pr_line_split", *args],
            cwd=self.root / folder,
            env=ENV if env is None else env,
            capture_output=True,
            text=True,
            check=False,
        )

    def split(self, folder: str = "") -> dict[str, tuple[int, int]]:
        """Run the script on base...head from a folder and read its table rows."""
        done = self.run("base", "head", folder=folder)
        assert done.returncode == 0, done.stderr
        return {name: _lines(cells[1]) for name, cells in _rows(done.stdout).items()}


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

    done = repo.run("base", "head")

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

    done = repo.run("base", "head")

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
    repo.git("checkout", "--quiet", "head")

    rows = repo.split()

    numstat = repo.git("diff", "--numstat", "base...head").splitlines()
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


def test_the_callers_diff_settings_do_not_change_the_split(repo: Repo) -> None:
    repo.commit(
        "function",
        {"src/total.py": _function_with_docstring(TEN_LINE_DOCSTRING)},
    )
    repo.advance_base()
    edited = _function_with_docstring(['"""Sum two numbers.', *TEN_LINE_DOCSTRING[1:]])
    repo.commit(
        "edit", {"src/total.py": edited.replace("return first", "return 0 + first")}
    )
    repo.git("config", "diff.noprefix", "true")
    repo.git("config", "diff.relative", "true")
    repo.git("config", "diff.interHunkContext", "20")

    rows = repo.split("src")

    assert rows.get("Docstrings") == (1, 1)
    assert rows.get("Code") == (1, 1)


def test_an_unknown_base_reports_gits_error(repo: Repo) -> None:
    done = repo.run("no-such-branch", "head")

    assert done.returncode == 1
    assert "no-such-branch" in done.stderr
    assert "Traceback" not in done.stderr


def test_without_git_on_the_path_it_stops_without_running_a_local_git(
    repo: Repo, tmp_path_factory: pytest.TempPathFactory
) -> None:
    marker = repo.root / "ran"
    local_git = repo.root / "git"
    local_git.write_text(f"#!/bin/sh\n: > '{marker}'\n", encoding="utf-8")
    local_git.chmod(0o755)
    no_git = tmp_path_factory.mktemp("no-git")

    done = repo.run("base", "head", env={**ENV, "PATH": str(no_git)})

    assert done.returncode == 1
    assert "git" in done.stderr
    assert "Traceback" not in done.stderr
    assert not marker.exists()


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


def test_a_base_that_looks_like_an_option_is_not_run_as_one(repo: Repo) -> None:
    written = repo.root / "written"

    done = repo.run(f"--output={written}", "head")

    assert done.returncode == 1
    assert not written.exists()


def test_a_missing_revision_argument_prints_the_usage(repo: Repo) -> None:
    done = repo.run("base")

    assert done.returncode == 2
    assert "BASE HEAD" in done.stderr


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

    done = repo.run("base", "head")

    shares = {name: cells[0] for name, cells in _rows(done.stdout).items()}
    assert shares == {
        "Code": "27%",
        "Docstrings": "0%",
        "Tests": "55%",
        "Other": "18%",
        "Total": "**100%**",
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

    done = repo.run("base", "head")

    types = {name: cells[2] for name, cells in _rows(done.stdout).items()}
    assert types == {
        "Code": "Python +3 / \N{MINUS SIGN}0",
        "Docstrings": "Python +1 / \N{MINUS SIGN}0",
        "Tests": "Python +2 / \N{MINUS SIGN}0",
        "Other": "TOML +1 / \N{MINUS SIGN}3<br>Markdown +2 / \N{MINUS SIGN}0",
        "Total": "",
    }


def test_a_small_footer_names_the_commit_the_table_is_built_from(
    repo: Repo,
) -> None:
    repo.commit("notes", {"notes.md": "one\n"})
    short = repo.git("rev-parse", "--short=7", "head").strip()
    repo.git("checkout", "--quiet", "base")

    done = repo.run("base", "head")

    lines = done.stdout.splitlines()
    assert lines[-2:] == ["", f"<sub>Built from {short}</sub>"]
    assert lines[-3].startswith("| **Total** |")


def test_added_counts_are_green_and_deleted_counts_red(repo: Repo) -> None:
    repo.commit("start", {"notes.md": "a\n"})
    repo.advance_base()
    repo.commit("edit", {"notes.md": "b\nc\n"})

    done = repo.run("base", "head")

    green = r"$\color{green}{\textsf{+2}}$"
    red = "$\\color{red}{\\textsf{\N{MINUS SIGN}1}}$"
    coloured = f"{green} / {red}"
    zero = (
        r"$\color{green}{\textsf{+0}}$ / " + "$\\color{red}{\\textsf{\N{MINUS SIGN}0}}$"
    )
    lines = done.stdout.splitlines()
    assert f"| Code | 0% | {zero} |  |" in lines
    assert f"| Other | 100% | {coloured} | Markdown {coloured} |" in lines
    assert f"| **Total** | **100%** | **{coloured}** |  |" in lines
