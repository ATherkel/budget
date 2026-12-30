# PR line split

Google-style docstrings make a pull request look bigger than it is. This
script splits a PR's changed lines into **Code**, **Docstrings**, **Tests** and
**Other**, so you can see at a glance how much of a PR is actual code. The PR
line split workflow posts its table as one comment on every PR and edits that
comment on each push. It is a review aid, not a gate.

## Run it

From the repository root, with the PR's base and head:

```sh
git diff -U999999 --find-renames main...HEAD \
  | python -m scripts.pr_line_split "$(git rev-parse HEAD)"
```

In PowerShell 7.4 or later:

```powershell
git diff -U999999 --find-renames main...HEAD |
  python -m scripts.pr_line_split (git rev-parse HEAD)
```

`-U999999` puts every line of each changed file in the diff, so the script can
find Python docstrings without calling git itself. A diff with less context is
refused.

## What you get

| Type | Share | Lines | File types |
| --- | --- | --- | --- |
| Code | 46% | +99 / −5 | YAML +59 / −0<br>Python +40 / −5 |
| Docstrings | 11% | +25 / −0 | Python +25 / −0 |
| Tests | 36% | +80 / −2 | Python +80 / −2 |
| Other | 7% | +12 / −3 | Markdown +12 / −3 |
| **Total** | **100%** | **+216 / −10** |  |

<sub>Built from 0cad386</sub>

In the PR comment, + counts are green and − counts red. The GitHub iOS app
doesn't render the colours, but github.com does.

- **Code:** the code file types below, outside `tests/`. Comments and blank
  lines count.
- **Docstrings:** module, class and function docstrings in Python outside
  `tests/`.
- **Tests:** every line under `tests/`.
- **Other:** everything else, such as Markdown, TOML, lock files and data.

## Change it

Everything you'd normally change is in [`settings.py`](settings.py).

Count Rust as code by adding a line to `FILE_TYPES`:

```python
FILE_TYPES = (
    ...,
    FileType(".rs", "Rust", Row.CODE),
)
```

Use `Row.OTHER` instead to list it under Other. To change a colour, set
`ADDED_COLOUR` or `DELETED_COLOUR` to another colour name, such as `"blue"`.

| File | Job |
| --- | --- |
| `settings.py` | rows, file types, colours |
| `diff.py` | parses the diff into each file's versions and changed lines |
| `counting.py` | puts each changed line in a row and file type |
| `table.py` | writes the Markdown table and footer |
| `__main__.py` | reads stdin and prints the comment |
