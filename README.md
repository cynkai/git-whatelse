# git whatelse

**Find files your diff may have missed.** Stage a change and ask Git which other files usually change with it. Each suggestion shows the counts and the commits behind it.

[Try the release](https://github.com/cynkai/git-whatelse/releases/latest) · [Use in a pull request](#use-in-a-pull-request) · [한국어](README.ko.md)

![In ten demo commits, the parser changed five times. Its test changed alongside it four times, twice the test's usual frequency.](docs/parser-history.png)

## Try it in 30 seconds

Download the single-file CLI and run the built-in example. You need Python 3.10+ and Git 2.31+. The demo creates its own temporary repository and cleans it up when it finishes.

```sh
curl -fLO https://github.com/cynkai/git-whatelse/releases/download/v0.2.0/git-whatelse.pyz
python3 git-whatelse.pyz demo
```

```text
1 staged path | 10 eligible historical commits

  tests/test_parser.py
    changed with src/parser.py in 4/5 commits (80%), 2.00x baseline
    evidence  8daa4b3ff7bf  19c4ad9a8b01  29497bcfdbb6
```

On your own repository, the evidence IDs open with `git show <id>`. The CLI reads local Git metadata and runs offline. It works across languages.

## Use it on a change

Install the Git subcommand with [uv](https://docs.astral.sh/uv/) or `pipx`. Git finds the installed `git-whatelse` executable on your PATH.

```sh
uv tool install 'git+https://github.com/cynkai/git-whatelse.git@v0.2.0'
```

| From a working tree | What you get |
| --- | --- |
| `git whatelse` | Companion files for the staged diff |
| `git whatelse --worktree` | Review staged, unstaged and untracked non-ignored paths together |
| `git whatelse --worktree --broader` | Fill unused slots with additional evidence-backed candidates |
| `git whatelse --base origin/main` | Review of committed changes since the merge base, using history up to that base |
| `git whatelse --json` | Paths, counts, scores and full evidence IDs |
| `git whatelse replay --broader --details --json` | Compare each hidden file with both co-change and frequency predictions |
| `git whatelse --help` | Thresholds and history-window options |

You can also run `python3 /path/to/git-whatelse.pyz` with any of the same arguments. Suggestions are advisory. A successful review exits with status 0, including when it finds suggestions. Invalid input or a Git error exits with status 2.

## What earns a suggestion?

In the example, the test changed in **4 of 5 parser edits** (80%) and **4 of 10 commits overall** (40%). Dividing those rates gives a **2× lift**. A file that appears in every commit has a lift of 1, so frequent changelog edits alone cannot earn it a suggestion with the defaults.

The default review looks back up to 500 first-parent commits. It requires at least 3 joint changes, 60% confidence and 1.2× lift. The strongest qualifying trigger represents each candidate. Up to three files are returned, ordered by confidence, joint count, lift and then path.

- A merge counts once, using its change against its first parent. Root commits, empty changes and commits touching more than 25 paths contribute no evidence.
- A suggestion must still be tracked in the index for staged or working-tree review, or present in HEAD for branch review. Paths already in the reviewed diff are excluded.
- Renames start a new path history. Shallow clones have less evidence, and a young repository may produce no suggestions. A common edit pattern is a reason to look at a file. The reviewer decides whether it needs a change.

Use `--broader` to fill open slots after the default recommendations. Additional candidates need at least two joint changes, 20% confidence and the same lift threshold. `--min-support` and `--min-confidence` control the first pass. The CLI labels these extra results `[broader]`; JSON sets their `broader` field to true.

For an early review before staging, `--worktree` combines the index and working tree. It skips Git clean filters and can report extra changes for filtered paths. It includes submodule checkout changes. To review edits inside a submodule, run the command from that submodule.

## Does it work in your repository?

`replay` hides one file in each of the latest eligible multi-file commits and predicts it using only earlier first-parent history. A commit ID selects the hidden file deterministically. A trial with a new path or zero suggestions still counts. The frequency baseline picks the most frequently changed earlier files outside the visible set. Both methods use the same trials and suggestion limit. Replay's candidate pool includes previously observed paths, including paths later deleted.

On **Pallets Click**, using 150 historical commits, 146 met the evidence criteria. The latest 30 eligible multi-file commits gave these results at the default thresholds. [Pinned revision](https://github.com/pallets/click/commit/08b803cf32ceb2ae6a772c62d5da42757a897d44)

| Method | Trials with a suggestion | Hidden file in top 3 |
| --- | ---: | ---: |
| File co-changes | 24/30 | 4/30 |
| Historical frequency | 30/30 | 7/30 |

Frequency won on this sample. One case illustrates what a co-change can surface. Given edits to `docs/utils.md` and `src/click/utils.py`, the first suggestion was the hidden `src/click/termui.py`. It had changed in four of the six earlier edits to `src/click/utils.py`. [Inspect the actual change](https://github.com/pallets/click/commit/a44e9f05edbfcea04b5ec91d4403976a50381c59)

Add `--details --json` to see each commit ID, the visible and hidden paths, the ranked candidates from both methods, and whether the hidden path appeared in earlier eligible commits.

On a separate benchmark with 420 trials across seven public repositories, `--broader` recovered 186 hidden files in the top three, up from 119 with the default. It displayed 754 candidates across those trials, up from 274. [Results, pinned revisions and reproduction](docs/benchmark.md)

Reproduce the first table in a fresh checkout with the CLI installed.

```sh
git clone https://github.com/pallets/click.git click-replay
git -C click-replay switch --detach 08b803cf32ceb2ae6a772c62d5da42757a897d44
git -C click-replay whatelse replay --history 150 --trials 30 --json
```

## Use in a pull request

The GitHub Action writes the review and clickable evidence commits to the workflow run's **job summary**. It needs read access to repository contents. Fetch full history so the action can find the merge base and earlier changes.

```yaml
name: Companion files
on: pull_request
permissions:
  contents: read
jobs:
  review:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v6
        with:
          ref: ${{ github.event.pull_request.head.sha }}
          fetch-depth: 0
          persist-credentials: false
      - uses: cynkai/git-whatelse@v0.2.0
```

Set `broader: 'true'` under the action's `with` block to include broader suggestions. You can also pass `history`, `top`, `min-support`, `min-confidence`, `min-lift` and `max-files` to match your local settings. For a manual workflow, set `base` to a locally available ref or commit.

## Development

```sh
python3 -m unittest discover -s tests -v
python3 git-whatelse demo
python3 scripts/build_zipapp.py dist/git-whatelse.pyz
```

The test suite uses real disposable Git repositories and the Python standard library. Contributions are welcome, especially small histories that reproduce a surprising recommendation. [Open an issue](https://github.com/cynkai/git-whatelse/issues) · [MIT license](LICENSE)
