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

<details>
<summary>What <code>-U999999</code> does and <code>diff.noprefix</code> handling</summary>
<code>-U999999</code> puts every line of each changed file in the diff, so the script can
find Python docstrings without calling <code>git</code> itself. Always pass it. The script
refuses a diff that it can tell is partial, but a short diff whose changes are
all in a file's first few lines looks complete and can count docstrings as
Code.

If your <code>git config</code> sets <code>diff.noprefix</code>, add
<code>--src-prefix=a/ --dst-prefix=b/</code>; the script stops without them.
</details>

### Stacked PRs

When a PR's base isn't the default branch, the workflow also counts the whole
stack up to this PR, from the default branch, and passes that diff in a file:

```sh
git diff -U999999 --find-renames main...HEAD > stack.diff
git diff -U999999 --find-renames lower-branch...HEAD \
  | python -m scripts.pr_line_split "$(git rev-parse HEAD)" --stack main stack.diff
```

The comment then shows the PR's own table under a "This PR" heading and the
stack's table folded below it. The fold's line gives the stack's total and its
Code share. A PR higher in the stack keeps the old total until it is pushed
again, and after a squash merge of a lower PR its lines can count twice until
the PRs above are rebased.

For a stack where the lower PR adds a small Python function and its test, and
this PR rewrites a line of notes that main already has, the comment reads:

<!-- stack example start -->
> **This PR**
>
> | Type | Share | Lines | File types |
> | --- | --- | --- | --- |
> | Code | 0% | $\color{green}{\textsf{+0}}$ / $\color{red}{\textsf{−0}}$ |  |
> | Docstrings | 0% | $\color{green}{\textsf{+0}}$ / $\color{red}{\textsf{−0}}$ |  |
> | Tests | 0% | $\color{green}{\textsf{+0}}$ / $\color{red}{\textsf{−0}}$ |  |
> | Other | 100% | $\color{green}{\textsf{+2}}$ / $\color{red}{\textsf{−1}}$ | Markdown, not README $\color{green}{\textsf{+2}}$ / $\color{red}{\textsf{−1}}$ |
> | **Total** | **100%** | **$\color{green}{\textsf{+2}}$ / $\color{red}{\textsf{−1}}$** |  |
>
> <details>
> <summary>Whole stack up to here, against main: $\color{green}{\textsf{+10}}$ / $\color{red}{\textsf{−1}}$, 18% code</summary>
>
> | Type | Share | Lines | File types |
> | --- | --- | --- | --- |
> | Code | 18% | $\color{green}{\textsf{+2}}$ / $\color{red}{\textsf{−0}}$ | Python $\color{green}{\textsf{+2}}$ / $\color{red}{\textsf{−0}}$ |
> | Docstrings | 9% | $\color{green}{\textsf{+1}}$ / $\color{red}{\textsf{−0}}$ | Python $\color{green}{\textsf{+1}}$ / $\color{red}{\textsf{−0}}$ |
> | Tests | 46% | $\color{green}{\textsf{+5}}$ / $\color{red}{\textsf{−0}}$ | Python $\color{green}{\textsf{+5}}$ / $\color{red}{\textsf{−0}}$ |
> | Other | 27% | $\color{green}{\textsf{+2}}$ / $\color{red}{\textsf{−1}}$ | Markdown, not README $\color{green}{\textsf{+2}}$ / $\color{red}{\textsf{−1}}$ |
> | **Total** | **100%** | **$\color{green}{\textsf{+10}}$ / $\color{red}{\textsf{−1}}$** |  |
>
> </details>
>
> <sub>Built from 0cad386</sub>
<!-- stack example end -->

## What we get

<!-- example start -->
> | Type | Share | Lines | File types |
> | --- | --- | --- | --- |
> | Code | 28% | $\color{green}{\textsf{+5}}$ / $\color{red}{\textsf{−0}}$ | YAML $\color{green}{\textsf{+4}}$ / $\color{red}{\textsf{−0}}$<br>Python $\color{green}{\textsf{+1}}$ / $\color{red}{\textsf{−0}}$ |
> | Docstrings | 28% | $\color{green}{\textsf{+5}}$ / $\color{red}{\textsf{−0}}$ | Python $\color{green}{\textsf{+5}}$ / $\color{red}{\textsf{−0}}$ |
> | Tests | 28% | $\color{green}{\textsf{+5}}$ / $\color{red}{\textsf{−0}}$ | Python $\color{green}{\textsf{+5}}$ / $\color{red}{\textsf{−0}}$ |
> | Other | 16% | $\color{green}{\textsf{+2}}$ / $\color{red}{\textsf{−1}}$ | Markdown, not README $\color{green}{\textsf{+2}}$ / $\color{red}{\textsf{−1}}$ |
> | **Total** | **100%** | **$\color{green}{\textsf{+17}}$ / $\color{red}{\textsf{−1}}$** |  |
>
> <sub>Built from 0cad386</sub>
<!-- example end -->

Added counts are green and deleted counts red.

> [!NOTE]
> The GitHub iOS app doesn't
> render the colours, but [github.com](https://github.com) does. A test checks that this example is
> the script's real output, so it can't go stale.

- **Code:** the code file types below, outside `tests/`. Comments and blank
  lines count.
- **Docstrings:** module, class and function docstrings in Python outside
  `tests/`.
- **Tests:** every line under `tests/`.
- **Other:** everything else, such as Markdown, TOML, lock files and data.

## Change it

Everything we would normally change is in [`settings.py`](settings.py).

Count Rust as code by adding a line to `FILE_TYPES`:

```python
FILE_TYPES = (
    ...,
    FileType(".rs", "Rust", Row.CODE),
)
```

Use `Row.OTHER` instead to list it under Other. For all useable types, see `class Row` in [settings.py](settings.py). Everything
under `tests/` counts as Tests, whatever its type.

To show one file by its own name, such as README.md as README, add it to
`FILE_NAMES`. A listed file name comes before its extension.

| File | Job |
| --- | --- |
| `settings.py` | rows, file types, colours |
| `diff.py` | parses the diff into each file's versions and changed lines |
| `counting.py` | puts each changed line in a row and file type |
| `table.py` | writes the Markdown table and footer |
| `__main__.py` | reads stdin and prints the comment |
