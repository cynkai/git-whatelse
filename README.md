# git whatelse

**Find the tests, docs, and changelogs you may have missed.** Git Whatelse checks which files tend to change together and shows the commits behind each recommendation. Run it locally or in a pull request.

[**Try it in your browser**](https://cynkai.github.io/git-whatelse/) · [Run on your repo](#use-it-on-a-change) · [Add to a pull request](#review-your-first-pull-request) · [Marketplace](https://github.com/marketplace/actions/git-whatelse) · [한국어](README.ko.md)

## Review your first pull request

[Preview committed changes locally](#preview-a-committed-pull-request) before adding a workflow. Already have a CI workflow? [Copy the step from the demo](https://cynkai.github.io/git-whatelse/#existing-ci-step) and paste it after a checkout with `fetch-depth: 0`. For a custom setup, [generate the step from the CLI](#add-a-step-to-existing-ci). If your repository requires full commit SHAs, [pin the workflow to a commit](#pin-the-workflow-to-a-commit).

1. On a branch in your repository, [install the workflow from your terminal](#install-the-workflow-from-your-terminal), or save the example below as `.github/workflows/companion-files.yml`. Commit and push the file.
2. Open or update a pull request from that branch. The workflow checks the event's head against its base and needs only read access to repository contents.
3. Open **Actions → Check companion files** and select the run for your PR. **Review companion files** publishes a notice with the suggestion count. Open the run's **Summary** for the report and links to evidence commits. If you expected a file to appear, [investigate zero suggestions](#investigate-zero-suggestions).

If the setup fails, look under **Annotations** in the run for a **Git Whatelse** error. For example, a shallow checkout with `require-full-history: 'true'` tells you where to set `fetch-depth: 0`. If a custom `base` cannot be resolved, check that the ref or commit is available in the checkout.

To show suggestions beside the change in **Files changed**, [enable file notices](#annotate-the-changed-files).

For a first run from a fork, a maintainer may need to approve the workflow in the base repository. [GitHub workflow approvals](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/approve-runs-from-forks)

<details>
<summary>Copy the complete pull request workflow</summary>

```yaml
name: Check companion files
on: pull_request
permissions:
  contents: read
jobs:
  review:
    name: Review companion files
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@d23441a48e516b6c34aea4fa41551a30e30af803 # v6
        with:
          ref: ${{ github.event.pull_request.head.sha }}
          fetch-depth: 0
          persist-credentials: false
      - uses: cynkai/git-whatelse@v0.72.0
        with:
          require-full-history: 'true'
          summary-notice: 'true'
```

</details>

The [full workflow template](https://github.com/cynkai/git-whatelse/blob/v0.72.0/examples/companion-files.yml) also supports merge queues and manual branch reviews. [Download or copy the workflow](https://cynkai.github.io/git-whatelse/#use-in-a-pull-request), or [copy the terminal installer](https://cynkai.github.io/git-whatelse/#install-workflow-command) to create it in your checkout.

### Install the workflow from your terminal

With [uv](https://docs.astral.sh/uv/) available, run this inside your Git working tree.

```sh
uvx --from https://github.com/cynkai/git-whatelse/releases/download/v0.72.0/git_whatelse-0.72.0-py3-none-any.whl git-whatelse init-action
```

It writes the full template with the matching Action version at the repository root and refuses to overwrite an existing workflow at that path. Review and commit the generated file before opening or updating your PR. If you already have the CLI installed, run `git whatelse init-action`. The standalone executable accepts `python3 git-whatelse.pyz init-action`.

Add `--suggestion-annotations` to the install command to show suggestions beside the changed lines in **Files changed**. It works with the same read permissions and can be combined with `--print` or `--action-sha`.

### Pin the workflow to a commit

If your repository requires full-length commit SHAs for Actions, use [GitHub CLI](https://cli.github.com/) to resolve the release tag in the official repository and pass the SHA to the installer. [GitHub Actions policy](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository)

```sh
sha=$(gh api repos/cynkai/git-whatelse/commits/v0.72.0 --jq .sha) &&
  uvx --from https://github.com/cynkai/git-whatelse/releases/download/v0.72.0/git_whatelse-0.72.0-py3-none-any.whl git-whatelse init-action --action-sha "$sha"
```

Add `--print` to print the YAML without writing a file. You can preview it from any directory or copy the pinned `uses:` line into an existing workflow.

### Preview a committed pull request

With `uv` available, check out your PR branch and fetch its target branch. This command reviews the committed change from the merge base and works with a clean checkout.

```sh
uvx --from https://github.com/cynkai/git-whatelse/releases/download/v0.72.0/git_whatelse-0.72.0-py3-none-any.whl git-whatelse --base origin/main
```

Replace `origin/main` with the fetched ref for your PR target, such as `upstream/release` for a fork targeting a release branch. Add `--markdown` to get a report you can paste into the PR.

### Investigate zero suggestions

When a committed review has eligible history and finds no matches, the report prints an `explain` command for the same base and head commits. Run it from a local checkout that contains both commits. Replace `PATH` with the repository-relative file you expected, quoting it if it contains spaces.

If you use the one-off CLI with `uv`, replace `BASE_COMMIT` and `HEAD_COMMIT` below with the IDs from the report and supply your file after `--`.

```sh
uvx --from https://github.com/cynkai/git-whatelse/releases/download/v0.72.0/git_whatelse-0.72.0-py3-none-any.whl git-whatelse explain --base BASE_COMMIT --head HEAD_COMMIT -- tests/test_parser.py
```

Keep the same review options. For example, place `--min-confidence 0.8` before `--` if the workflow used `min-confidence: '0.8'`. The explanation shows whether the file already changed, was filtered out, or missed an evidence threshold. [Explanation verdicts](#explain-a-path)

PR reviews read `.whatelse.json` from the base revision. If you introduce or update it in this PR, [preview the proposed settings in the job summary](#preview-policies-in-the-job-summary).

### See a PR review

In [PR #70](https://github.com/cynkai/git-whatelse/pull/70), a change to `scripts/action_summary.py` prompted a suggestion to check `tests/test_action_summary.py`. The two files changed together in 31 of 32 prior edits to the script (97%, 1.97× the test's usual change rate). Open an [evidence commit](https://github.com/cynkai/git-whatelse/commit/3415d7aa208445471e8623300ee539419275f623) to see one of those edits, or view the [successful Actions run](https://github.com/cynkai/git-whatelse/actions/runs/47585848973) with its one-suggestion notice.

## Try it without installing

In the browser demo, edit a sample parser, add its test to the change, or raise the confidence threshold. The page shows what the CLI reports in each case and the commits it uses as evidence.

To run the same parser example in your terminal, download the standalone CLI. It needs Python 3.10+ and Git 2.31+. The demo creates and removes its own temporary Git repository.

```sh
curl -fLO https://github.com/cynkai/git-whatelse/releases/download/v0.72.0/git-whatelse.pyz
python3 git-whatelse.pyz demo
```

```text
  tests/test_parser.py
    changed with src/parser.py in 4/5 commits (80%), 2.00x baseline
    evidence  8daa4b3ff7bf  19c4ad9a8b01  29497bcfdbb6
```

On your own repository, open an evidence commit with `git show <id>`. The CLI reads local Git metadata and runs offline across languages.

## Use it on a change

With [uv](https://docs.astral.sh/uv/) available, run this from your repository to review local changes once. It uses the release wheel without adding a command to your PATH.

```sh
uvx --from https://github.com/cynkai/git-whatelse/releases/download/v0.72.0/git_whatelse-0.72.0-py3-none-any.whl git-whatelse --worktree
```

For regular use, install the Git subcommand.

```sh
uv tool install https://github.com/cynkai/git-whatelse/releases/download/v0.72.0/git_whatelse-0.72.0-py3-none-any.whl
git whatelse --worktree           # review edits before staging
git whatelse                      # review the staged diff
git whatelse --base origin/main   # review the committed branch
```

<details>
<summary>Install offline or from source</summary>

The release also provides `SHA256SUMS` for checking the wheel and the standalone executable.

```sh
curl -fLO https://github.com/cynkai/git-whatelse/releases/download/v0.72.0/git_whatelse-0.72.0-py3-none-any.whl
uv tool install --offline ./git_whatelse-0.72.0-py3-none-any.whl
```

To build from a tag, use `uv tool install 'git+https://github.com/cynkai/git-whatelse.git@v0.72.0'`.

</details>

<details>
<summary>Review, explanation, and replay commands</summary>

| From a working tree | What you get |
| --- | --- |
| `git whatelse` | Companion files for the staged diff |
| `git whatelse --worktree` | Review staged, unstaged and untracked non-ignored paths together |
| `git whatelse --worktree --focus 'src/**'` | Use changed source files as the starting points for recommendations |
| `git whatelse --worktree --broader` | Fill unused slots with candidates from earlier commits that resemble the whole change |
| `git whatelse --worktree --broader --broader-ranking pair-confidence` | Choose those candidates by their strongest pair with one changed path |
| `git whatelse --worktree --follow-renames` | Find evidence under earlier names and show suggestions under current paths |
| `git whatelse --exclude-suggestion 'yarn.lock'` | Fill recommendation slots with other candidates |
| `git whatelse --include-suggestion 'tests/**'` | Rank recommendations within the test directory |
| `git whatelse --base origin/main` | Review of committed changes since the merge base, using history up to that base |
| `git whatelse --base origin/main --head origin/topic` | Review another committed branch without switching checkouts |
| `git whatelse --base origin/main --compare-policy candidate.json` | See which suggestions a proposed policy changes on this branch |
| `git whatelse --json` | Paths, counts, scores and full evidence IDs |
| `git whatelse --markdown` | Copy a review summary into a pull request or a document |
| `git whatelse explain PATH` | See why one path was suggested or omitted |
| `git whatelse replay --broader --details --json` | Compare each hidden file with both co-change and frequency predictions |
| `git whatelse replay --diagnose` | Count why co-change replay recovered or missed each hidden file |
| `git whatelse replay --top-curve 1 --top-curve 3 --top-curve 5` | Compare recommendation limits on the same trials |
| `git whatelse replay --revision REF --lookback 150` | Reproduce a run with a fixed history window per trial |
| `git whatelse replay --focus 'src/**'` | Evaluate historical changes with a visible path under `src/` |
| `git whatelse replay --hidden-path 'tests/**'` | Evaluate trials where the hidden file is a test |
| `git whatelse replay --tracked-only` | Limit candidates to paths tracked before each held-out change |
| `git whatelse replay --follow-renames` | Evaluate using exact moves recorded before each trial |
| `git whatelse replay --compare broader` | Compare two settings on the same held-out trials |
| `git whatelse replay --compare-policy candidate.json` | Compare one or more proposed ranking policies against the current settings |
| `git whatelse replay --compare broader --markdown` | Share a replay or paired comparison as Markdown |
| `git whatelse config` | Show the effective settings and where they came from |
| `git whatelse -h` | Thresholds and history-window options |

You can also run `python3 /path/to/git-whatelse.pyz` with any of the same arguments. Suggestions are advisory. A successful review exits with status 0, including when it finds suggestions. If the reader closes the output pipe before the report is written, the command exits with status 1. Invalid input or a Git error exits with status 2.

The JSON report for a regular review or demo includes the effective `settings`, `history_limit`, and `follow_renames` values. These reflect the policy and any command-line overrides used for that run.

</details>

## Try it on Pallets Click

A Click commit fixed the spacing of a deprecation label and touched only `src/click/core.py`. Git Whatelse suggests checking `CHANGES.rst`. The two files changed together in 24 of 30 prior edits to the source, **80%**, almost twice the changelog's usual change rate. [Inspect the Click commit](https://github.com/pallets/click/commit/0039359443e73ab1034c63a1f6d58aba22c0ebc8)

```sh
git clone --filter=blob:none --no-checkout https://github.com/pallets/click.git click-whatelse
commit=0039359443e73ab1034c63a1f6d58aba22c0ebc8
git -C click-whatelse whatelse --base "$commit^" --head "$commit" --history 150 --no-config
```

The review compares that commit with its parent without checking out files. Treat the suggestion as a cue to check the release notes. The [replay benchmark](docs/benchmark.md) measures recovery of historical edits across seven repositories.

If this helped you catch a companion change, [star the repository on GitHub](https://github.com/cynkai/git-whatelse) to find it again.

## Share settings with your team

Commit a `.whatelse.json` file at the repository root. Set the options your team wants to share.

```json
{
  "history": 800,
  "top": 4,
  "min-support": 3,
  "min-confidence": 0.6,
  "min-lift": 1.2,
  "max-files": 25,
  "broader": true,
  "follow-renames": true,
  "exclude-suggestions": ["yarn.lock", "docs/generated/**"]
}
```

Explicit command-line flags and Action inputs override the file. Omitted keys use the built-in values. Use `--no-broader` or `--no-follow-renames` to turn a feature off for one run. Use `--no-config` to start from the built-in settings. The equivalent Action input is `use-config: 'false'`.

Local review and replay read the working-tree file so you can try new settings before committing. Replay uses the ranking thresholds, `broader` and `broader-ranking`. Pass `--follow-renames` explicitly to enable rename-aware replay. The demo uses its own defaults. Branch review and the GitHub Action read the file committed at the target ref supplied as `--base`. Co-change evidence still comes from the merge base and earlier commits. The PR can propose changes to the settings for future reviews.

Use `git whatelse config --json` to inspect the effective settings, or add `--base origin/main` to see what a branch review would use. The file must be a UTF-8 JSON object up to 64 KiB and may start with a UTF-8 byte-order mark. The same encoding is accepted in proposed policy files. Unknown keys, duplicate keys and invalid values produce an error naming the source.

## Exclude paths from suggestions

Add `exclude-suggestions` to the repository policy for paths your team already reviews through a separate process. Patterns match complete repository-relative paths and are case-sensitive. Use forward slashes. The wildcards `*`, `?`, and bracket expressions match within one path component. Use `**` as a whole component to match zero or more levels. For example, `yarn.lock` matches the root file, `**/yarn.lock` also matches nested copies, and `docs/generated/**` matches the directory and everything below it. All matching rules exclude a path.

The filter applies to both recommendation methods before the top-K limit. Historical counts and visible changed paths still contribute to the scores, and rename-aware review matches the displayed current path. Replay keeps the same hidden paths and trial count. With exclusions active it reports `excluded_hidden`, and `--details --json` identifies each `hidden_excluded` trial. Excluded hidden paths count as misses for both methods.

Repeat `--exclude-suggestion PATTERN` to replace the policy list for one run. Use `--clear-exclusions` to remove exclusions while keeping the other policy settings. The Action accepts a JSON array in the `exclude-suggestions` input. Set it to `'[]'` to clear the list for a workflow run.

At a pinned Prettier revision, a simulated edit to `plugin-oxc.js` put `yarn.lock` in the top three. With that path excluded, `knip.config.js` filled the slot. The scores and evidence for `package.json` and `plugin-yuku.js` were identical. [Pinned revision](https://github.com/prettier/prettier/commit/e881247bf79f12064ed11632d46240ccc9a51ebe)

```sh
git clone https://github.com/prettier/prettier.git prettier-exclusions-demo
cd prettier-exclusions-demo
git switch --detach e881247bf79f12064ed11632d46240ccc9a51ebe
printf '\n// git-whatelse exclusion trial\n' >> scripts/build/packages/plugin-oxc.js
git whatelse --worktree --no-config
git whatelse --worktree --no-config --exclude-suggestion 'yarn.lock'
```

## Limit suggestions to matching paths

```sh
git whatelse --worktree --include-suggestion 'tests/**' --include-suggestion '**/*_test.go'
git whatelse replay --include-suggestion 'tests/**' --details --json
```

With an allowlist, a candidate qualifies for ranking when it matches any supplied pattern and passes the existing exclusions. The command applies the filter before the recommendation limit, using the same history and changed paths for scoring. `explain` reports when a path falls outside the allowlist.

Add an `include-suggestions` array to `.whatelse.json` or pass the array to the GitHub Action input of the same name. Repeated CLI flags replace the policy list. Use `--clear-inclusions` or an empty Action array to clear it for one run. Replay uses the same held-out trials and marks hidden files outside the list with `hidden_outside_inclusions` in detailed JSON. They remain in the hit-rate denominator.

In a clean checkout of the pinned Click revision, edit `src/click/testing.py` and compare these runs. The tests-only list is `tests/test_testing.py`, `tests/test_termui.py` and `tests/test_stream_lifecycle.py` in order. [Pinned Click revision](https://github.com/pallets/click/commit/08b803cf32ceb2ae6a772c62d5da42757a897d44)

```sh
printf '\n# Suggestion filter trial\n' >> src/click/testing.py
git whatelse --worktree --no-config --broader --history 150
git whatelse --worktree --no-config --broader --history 150 --include-suggestion 'tests/**'
```

## What earns a suggestion?

In the example, the test changed in **4 of 5 parser edits** (80%) and **4 of 10 commits overall** (40%). Dividing those rates gives a **2× lift**. A file that appears in every commit has a lift of 1, so frequent changelog edits alone cannot earn it a suggestion with the defaults.

The default review looks back up to 500 first-parent commits. It requires at least 3 joint changes, 60% confidence and 1.2× lift. The strongest qualifying trigger represents each candidate. Up to three files are returned, ordered by confidence, joint count, lift and then path.

- A merge counts once, using its change against its first parent. Root commits, empty changes and commits touching more than 25 paths contribute no evidence.
- A suggestion must still be tracked in the index for staged or working-tree review, or present in HEAD for branch review. Paths already in the reviewed diff are excluded.
- Shallow clones have less evidence, and a young repository may produce no suggestions. A common edit pattern is a reason to look at a file. The reviewer decides whether it needs a change.

Use `--broader` to fill open slots after the default recommendations. Additional candidates need at least two joint changes with a changed path and the same lift threshold. They are chosen by the whole change instead of one pair at a time. Each earlier commit that touched a changed path counts once. Commits sharing more of the changed paths count more, and large commits count less. A candidate's score is its weighted share of those commits. Extra candidates need a score of at least 0.075 and appear in score order. `--min-support` and `--min-confidence` control the first pass. The CLI labels these extra results `[broader]`; JSON sets their `broader` field to true. `git whatelse explain PATH --broader` shows a candidate's score.

Add `--broader-ranking pair-confidence` for the earlier rule. It requires 20% confidence with one changed path and orders the extra results by that pair. On the held-out benchmark it recovered 186 of 420 hidden files instead of 204, with 754 suggestions instead of 758. On 600 trials from five repositories that played no part in choosing the score, it recovered 252 instead of 266. Share it with `"broader-ranking": "pair-confidence"` in `.whatelse.json`. [Method and per-repository results](docs/benchmark.md#rank-broader-suggestions-by-similar-commits)

Review and replay reports name the ranking method whenever broader suggestions are enabled.

For an early review before staging, `--worktree` combines the index and working tree. It skips Git clean filters and can report extra changes for filtered paths. It includes submodule checkout changes. To review edits inside a submodule, run the command from that submodule.

## Focus on part of a change

```sh
git whatelse --base origin/main --focus 'src/**' --focus 'packages/ui/**'
git whatelse explain tests/test_parser.py --worktree --focus 'src/**'
```

Every changed path that matches any supplied pattern can trigger recommendations. The report counts all changed paths, and every already changed path stays out of the suggestions. A matching source edit can still suggest a test or document in another directory. The original history window and thresholds apply.

The patterns use the same [repository-relative syntax](#exclude-paths-from-suggestions) as suggestion exclusions. The JSON report includes `focus_patterns` and `focus_paths` when focus is set. Review, explanation and Markdown all use the selected trigger paths. Use the reported new path to focus a file move.

## Keep evidence after a move

Use `--follow-renames` with staged, working-tree or branch review. It follows exact-content moves, uses current names in suggestions, and lists earlier paths near the evidence. A historical move contributes a path transition. Its accompanying edits can contribute evidence. When a path is added again, it starts a new lifetime.

Branch review traces exact moves through first-parent commits back to the merge base within the `--history` limit. For a base outside that chain or beyond the limit, it uses the exact moves in the base-to-HEAD diff. Branch commits establish path lineage, while evidence still comes from the base and its ancestors. Copies and moves with simultaneous content edits can start a fresh history. Replay can evaluate this policy by adding `--follow-renames`. [Git rename detection](https://git-scm.com/docs/git-diff#Documentation/git-diff.txt---find-renamesltngt)

With `--worktree --follow-renames`, a move can link a missing tracked file to a single added regular file with identical raw bytes. The destination can be untracked, marked with `git add -N`, or staged on its own. If `git add -u` has staged only the deletion, the command uses the source recorded in `HEAD`. The match requires one source and one destination for that content. Both paths remain in the change list, and evidence uses the destination as the trigger. The command leaves the index untouched. Clean filters and line-ending conversion stay outside the raw-byte comparison, so transformed files may require staging for Git to recognize the move.

In a staged review with `--follow-renames`, an intent-to-add placeholder becomes eligible only after Git stages the file's content.

If the destination's deletion is staged and a different file moves into that path, the new destination uses the incoming file's co-change history.

On a disposable Click checkout, moving `testing.py` before staging still recovers `tests/test_testing.py` and `docs/testing.md`. Each changed alongside it in six of ten earlier edits. The JSON report links `src/click/testing_moved.py` to `src/click/testing.py` in `previous_paths`. [Pinned Click revision](https://github.com/pallets/click/commit/08b803cf32ceb2ae6a772c62d5da42757a897d44)

```sh
git clone -c core.autocrlf=false https://github.com/pallets/click.git click-move-demo
cd click-move-demo
git switch --detach 08b803cf32ceb2ae6a772c62d5da42757a897d44
mv src/click/testing.py src/click/testing_moved.py
git whatelse --worktree --follow-renames --broader --history 150 --no-config --json
```

At PyPA Packaging’s pinned source-layout migration, manually editing `src/packaging/version.py` produced zero suggestions in ordinary review. With `--follow-renames`, the tool found `tests/test_version.py` in 15 of 25 earlier edits. An edit to `src/packaging/tags.py` similarly recovered `tests/test_tags.py` with 29 of 40. These are simulated edits at a real migration. [Migration commit](https://github.com/pypa/packaging/commit/df5f9dcbbfe797bbf23691c370348b18531ad7bd)

Reproduce the version example in a disposable checkout with the CLI installed.

```sh
git clone https://github.com/pypa/packaging.git packaging-rename-demo
cd packaging-rename-demo
git switch --detach df5f9dcbbfe797bbf23691c370348b18531ad7bd
printf '\n# git-whatelse reproducible trial\n' >> src/packaging/version.py
git whatelse --worktree --history 420
git whatelse --worktree --history 420 --follow-renames
```

## Explain a path

Run `git whatelse explain PATH` after staging a change. Add `--worktree` or `--base REF` to inspect the same scope as a regular review. Use Git paths relative to the repository root, even from a subdirectory. A leading `./` is optional, wildcard characters are literal, and `--` lets you pass a path beginning with a dash.

The result distinguishes a recommended file from one that falls below the thresholds, qualifies beyond the result limit, matches an exclusion, or is already part of the change. It also reports untracked paths, an empty change and zero joint changes in the eligible history. When there is scored evidence, the CLI gives the observed counts and commit IDs. For a threshold miss involving several changed paths, it shows the pair that missed the fewest primary thresholds, with the usual score ordering as a tie-break.

For `no_cochanges`, `candidate_commits` in JSON and the terminal count show how often the candidate itself appeared in the eligible window. Zero identifies a file that was absent from the evidence used for this review.

With `--broader`, the explanation of a rejected pair lists the broader thresholds it missed. JSON exposes them in `failed_broader_thresholds`, using either the pair-confidence or similar-commit score threshold for the active ranking.

```sh
git whatelse explain tests/test_parser.py
git whatelse explain --base origin/main tests/test_parser.py --json
git whatelse explain tests/test_parser.py --worktree --all-triggers
```

Add `--markdown` to share a file's verdict, thresholds and evidence in a review. With `--repository-url https://github.com/OWNER/REPO`, the history tip and evidence commits become links. Without a URL, the report includes their full commit IDs.

Add `--all-triggers` to inspect one row per changed path in the selected review scope. Each row shows whether the pair passed the primary thresholds, qualified through `--broader`, fell below the thresholds, or had no joint changes. The row includes counts and evidence commits when available. It lists failed primary thresholds for broader or below-threshold pairs. With `--broader` enabled, a below-threshold row also lists any broader thresholds it missed, even if another changed path earns the recommendation. In JSON, affected `trigger_details` rows include `failed_broader_thresholds`. Combine `--all-triggers` with `--focus` to inspect only selected changed paths.

With `--json`, the optional `trigger_details` array is in path order. A path outside the candidate pool, already changed, or excluded from suggestions has an empty array. The `rank` field gives the position in the displayed shortlist. For `outside_top`, `qualified_rank` gives the position before the result limit, with primary candidates ahead of broader candidates.

At a pinned Pallets Click revision, an edit to `src/click/testing.py` leaves `tests/test_testing.py` outside the recommendations. Explanation shows 16 joint changes out of 29, or 55.2% confidence, below the default 60% minimum. With `--min-confidence 0.55`, the same candidate is recommended. In the Prettier example, `knip.config.js` qualifies at position four with the default settings. Setting `--top 4` includes it. [Pinned Click revision](https://github.com/pallets/click/commit/08b803cf32ceb2ae6a772c62d5da42757a897d44) · [Prettier example](#exclude-paths-from-suggestions)

Reproduce the Click case in a disposable checkout.

```sh
git clone https://github.com/pallets/click.git click-explain-demo
cd click-explain-demo
git switch --detach 08b803cf32ceb2ae6a772c62d5da42757a897d44
printf '\n# git-whatelse explanation trial\n' >> src/click/testing.py
git whatelse explain tests/test_testing.py --worktree --no-config
```

In the same checkout, edit three more paths and ask for every pair in the 150-commit window.

```sh
printf '\n# explanation trial\n' >> docs/testing.md
printf '\n# explanation trial\n' >> docs/documentation.md
printf '\n# explanation trial\n' >> src/click/utils.py
git whatelse explain tests/test_testing.py --worktree --no-config \
  --history 150 --min-confidence .70 --broader --all-triggers
```

| Changed path | Joint edits | Pair outcome |
| --- | ---: | --- |
| `docs/documentation.md` | 0/8 | No joint changes in the window |
| `docs/testing.md` | 5/6 | Passes the primary thresholds |
| `src/click/testing.py` | 6/10 | Qualifies through broader suggestions |
| `src/click/utils.py` | 2/11 | Qualifies through broader suggestions |

The explanation reports a similar-commit score of about 0.408 for `tests/test_testing.py`. That passes the 0.075 floor, so pairs with at least two joint edits and enough lift qualify through broader suggestions. With `--broader-ranking pair-confidence`, the `src/click/utils.py` pair falls below the thresholds at 18% confidence.

## Does it work in your repository?

`replay` hides one file in each of the latest eligible multi-file commits and predicts it using only earlier first-parent history. A commit ID selects the hidden file deterministically. A trial with a new path or zero suggestions still counts. The frequency baseline picks the most frequently changed earlier files outside the visible set. Both methods use the same trials and suggestion limit. By default, the candidate pool includes every path observed earlier in the training window.

On **Pallets Click**, using 150 historical commits, 146 met the evidence criteria. The latest 30 eligible multi-file commits gave these results at the default thresholds. [Pinned revision](https://github.com/pallets/click/commit/08b803cf32ceb2ae6a772c62d5da42757a897d44)

| Method | Trials with a suggestion | Hidden file in top 3 |
| --- | ---: | ---: |
| File co-changes | 24/30 | 4/30 |
| Historical frequency | 30/30 | 7/30 |

Frequency won on this sample. One case illustrates what a co-change can surface. Given edits to `docs/utils.md` and `src/click/utils.py`, the first suggestion was the hidden `src/click/termui.py`. It had changed in four of the six earlier edits to `src/click/utils.py`. [Inspect the actual change](https://github.com/pallets/click/commit/a44e9f05edbfcea04b5ec91d4403976a50381c59)

Add `--details --json` to see each commit ID, the visible and hidden paths, the ranked candidates from both methods, and whether the hidden path appeared in earlier eligible commits.

Use `--revision REF` to pin a replay to a commit, tag or branch without checking it out. A pinned replay reads the policy committed at that revision. Replay reports identify the tool version as well as the history commit. Use `--no-config` for a benchmark with built-in settings plus explicit flags.

Use `--lookback N` to give every trial exactly N immediately preceding first-parent commits. The history budget (`--history`) covers both the requested trials and their training records. A commit without a full window is skipped. Empty or bulk commits use a slot in the window and follow the normal rules for scoring eligibility. `--skip-trials N` moves past the newest N eligible trials, which lets you use older trials while saving recent ones for validation.

Replay without `--lookback` uses one shared history window with a strictly earlier cutoff for each trial. JSON reports `trials` and `requested_trials` as well as the configured `history_limit` and the actual `history_commits` read. It also includes `lookback` and `skip_trials`, even at their defaults. Add `--details` to see `training_commits` and `eligible_training_commits` for each trial. Terminal output flags a sample that falls short of the requested trial count.

Saved replay JSON includes the effective ranking `settings`, including command-line overrides. Comparisons expose `baseline_settings` and `variant_settings` for each side. For `--compare broader`, these record `broader` as false and true respectively.

Add `--tracked-only` to use a candidate pool closer to a live review. Both co-change and frequency ranking can then suggest only paths tracked in the held-out commit's first parent. Replay still uses the same hidden path, historical counts and sample of commits. If the hidden path was absent from the parent, the trial remains a miss and is counted in `untracked_hidden`. With `--details --json`, each trial also reports `hidden_tracked`.

Add `--follow-renames` to evaluate exact moves. This implies `--tracked-only` and uses the same held-out commits and hidden paths. Each training window is projected onto the paths in that trial's first parent, using only moves in its earlier training records. A move-only record supplies path history, while its other edits can contribute to scoring. Detailed JSON reports the number of eligible projected commits. [Replay a PyPA Packaging move](docs/benchmark.md#evaluate-exact-renames)

On a separate benchmark with 420 trials across seven public repositories, `--broader` recovered 204 hidden files in the top three, up from 119 with the default. It displayed 758 candidates across those trials, up from 274. The earlier pair-confidence ranking of broader candidates recovered 186 with 754 candidates. [Results, pinned revisions and reproduction](docs/benchmark.md)

Reproduce the first table in a fresh checkout with the CLI installed.

```sh
git clone https://github.com/pallets/click.git click-replay
git -C click-replay switch --detach 08b803cf32ceb2ae6a772c62d5da42757a897d44
git -C click-replay whatelse replay --history 150 --trials 30 --json
```

## Focus replay on visible paths

```sh
git whatelse replay --focus 'src/**' --focus 'tests/**' \
  --lookback 150 --trials 30 --details --json
```

A trial qualifies if at least one visible path matches any supplied pattern. Use the same [repository-relative patterns](#exclude-paths-from-suggestions) as suggestion exclusions. Quote patterns so your shell passes them to the command.

Replay chooses the hidden file by the usual deterministic rule, then selects matching trials before applying `--skip-trials` and `--trials`. Each selected trial uses all its other changed files and its full earlier training window. JSON records the patterns in `focus_patterns`.

Use the same focus with `--compare` or `--compare-policy` to compare settings on a common sample. Different focus patterns can select different commits. [Click example](docs/benchmark.md#focus-replay-on-visible-paths)

Add `--focus-triggers` to measure how a focused review would rank the same trial.

```sh
git whatelse replay --focus 'src/**' --focus-triggers --lookback 150 \
  --trials 30 --diagnose --details --json
```

Only matching visible paths score co-changes and supply diagnostic evidence. All visible paths stay out of the candidates for both predictors. The held-out paths, training windows and frequency baseline stay the same. JSON adds `focus_triggers: true`, and comparisons apply this scope to every policy.

## Evaluate a subset of hidden files

```sh
git whatelse replay --focus 'src/**' --hidden-path 'tests/**' \
  --history 1200 --lookback 150 --trials 30 --details --json
```

`--hidden-path` checks the file replay already hid, keeping its original choice and earlier training window. Repeat it to match any of several repository-relative patterns. With `--focus`, a trial must satisfy both the hidden-file and visible-path filters before the trial offset and limit apply.

JSON includes `hidden_path_patterns` when set. A comparison applies the same filters to all policies. Use `--include-suggestion` or `include-suggestions` in a candidate policy to restrict which paths the model can suggest. [Click test-only comparison](docs/benchmark.md#evaluate-a-subset-of-hidden-files)

## Diagnose replay outcomes

```sh
git whatelse replay --diagnose --tracked-only --history 1200 --lookback 150
git whatelse replay --diagnose --compare broader --details --json
```

`--diagnose` counts one outcome per hidden file for the co-change shortlist. The following outcomes are checked in order.

| Status | Meaning |
| --- | --- |
| `recommended` | The shortlist contains the hidden file. |
| `untracked` | With tracked candidates, the file was absent from the trial's first parent. |
| `excluded` | The file matched a suggestion exclusion. |
| `outside_inclusions` | The file matched none of the configured suggestion inclusions. |
| `unseen_in_history` | The file was absent from the eligible training history. |
| `no_cochanges` | The file appeared in that history without a joint edit with any scoring trigger. |
| `below_threshold` | The file had joint edits, but no pair qualified under the enabled ranking rules. |
| `outside_top` | At least one pair qualified and the shortlist filled before reaching the file. |

JSON includes totals in `diagnostics` and, with `--details`, each trial's `hidden_status`. Comparisons include `baseline_diagnostics` and `variant_diagnostics`, and detail rows label each side's hidden status. With multiple policies, each candidate includes its own variant counts. Training windows, predictions and the frequency baseline use the existing replay settings.

With `--diagnose --details --json`, a trial that reaches pair scoring also includes `hidden_evidence` if a joint edit exists. Its `rank` is the file's one-based position among qualified candidates before the top-K limit, with primary candidates followed by broader candidates. If no pair qualifies under the enabled ranking rules, the rank is `null` and the report shows the closest pair, chosen by the fewest failed primary thresholds and then the usual primary order.

The evidence includes the trigger path, joint-edit counts, confidence, lift and up to three earlier commit IDs. `failed_primary_thresholds` lists the primary criteria the pair missed, including for candidates that qualified through broader ranking. When broader ranking is enabled and the closest pair still fails, `failed_broader_thresholds` identifies its failed broader criteria. With similar-commit broader ranking, the evidence also shows the path's `similarity` score and `broader_min_similarity`. Text explanations and Markdown reports preserve the score's precision so values near the minimum remain distinguishable. Diagnosed Markdown rows label qualified files as primary or broader, including those outside the display limit. Comparisons show evidence under `baseline_hidden_evidence` and `variant_hidden_evidence`. [Click examples](docs/benchmark.md#explain-the-two-gained-hits)

## Compare recommendation limits

```sh
git whatelse replay --broader --tracked-only --history 1200 --lookback 150 \
  --top-curve 1 --top-curve 3 --top-curve 5
```

Each limit reports hidden-file hits, trials with suggestions, and the total number of suggestions displayed across the sample. The frequency baseline uses the same limits. Replay ranks candidates once per method, policy and trial and measures the prefixes at the requested limits.

Repeat `--top-curve K` with positive integers. The report sorts and deduplicates limits while the usual summary, diagnoses and detailed shortlists use the configured `--top`. JSON lists points in `top_curve`, or `baseline_top_curve` and `variant_top_curve` in a comparison. With multiple policies each candidate has its own variant curve. [Click comparison](docs/benchmark.md#compare-recommendation-limits)

## Compare replay settings

Use `--compare` to measure one setting on the same commit and hidden path in each trial.

| Comparison | Baseline | Variant |
| --- | --- | --- |
| `--compare broader` | Default thresholds | Default recommendations plus broader candidates |
| `--compare tracked-only` | Previously observed paths | Paths present in each trial's first parent |
| `--compare follow-renames` | Literal paths, tracked candidates | Earlier exact renames, tracked candidates |
| `--compare focus-triggers` | Scores all visible paths | Scores only `--focus` matches |

The chosen setting is off on the baseline and on for the variant. Both sides use the same other settings, history limit, trial offset and raw training window. Use literal paths for `--compare tracked-only`. For `--compare follow-renames`, the number of eligible training records may change when exact moves are projected into the earlier history.

```sh
git whatelse replay --compare broader --lookback 150 --trials 60
git whatelse replay --compare follow-renames --broader --details --json
git whatelse replay --compare focus-triggers --focus 'src/**' --details --json
```

With `--compare focus-triggers`, `--focus` selects the same trials for both sides and the frequency predictions are identical. The comparison sets the trigger scope for each side, so omit the standalone `--focus-triggers` flag. Detailed JSON reports each side's predictions and `baseline_profile.focus_triggers` and `variant_profile.focus_triggers` identify the scoring scopes.

The report shows top-K hits, the number of trials with suggestions, and how many candidates each side displayed across all trials. A gained hit means the variant recovered a file the baseline missed. A lost hit is the reverse. Add `--details --json` to see both prediction lists for each trial. [Paired benchmark](docs/benchmark.md#compare-one-setting-at-a-time)

### Compare proposed policy files

```sh
printf '%s\n' '{"top":5}' > top-five.json
printf '%s\n' '{"min-confidence":0.55}' > confidence-55.json
git whatelse replay --compare-policy top-five.json --compare-policy confidence-55.json \
  --broader --tracked-only --lookback 150 --trials 60
```

The baseline uses the effective settings from `.whatelse.json` and your command-line flags. With `--revision`, the baseline reads its policy from the pinned commit. The candidate JSON file is read from disk, with relative paths interpreted from the command's working directory. It overrides only the keys you list, including ones set by flags. `--no-config` skips the repository policy and still reads the explicit candidate file.

The candidate can set `top`, `min-support`, `min-confidence`, `min-lift`, `broader`, `broader-ranking`, `exclude-suggestions` and `include-suggestions`. Set `"broader": false` to disable broader suggestions or use an empty path array to clear the corresponding filter. Every policy uses the same historical sample and path-tracking options, with its own `top` limit. Use either `--compare-policy` or `--compare` on a run.

Repeat `--compare-policy` to evaluate several files in one run. Each file is applied independently to the shared baseline. With two or more files, JSON contains a `candidates` array in command-line order. Add `--details --json` for each policy's paired predictions. [Policy comparison benchmark](docs/benchmark.md#compare-a-proposed-ranking-policy)

## Compare policies on your current changes

```sh
printf '%s\n' '{"include-suggestions":["tests/**"]}' > tests-only.json
git whatelse --base origin/main --compare-policy tests-only.json
```

The baseline uses the effective review policy, including any command-line overrides. Each candidate JSON overrides its own settings, using the same fields as [replay policy comparisons](#compare-proposed-policy-files). All policies use the same changed paths, earlier history, focus and rename mode.

Omit `--base` to compare staged changes, or use `--worktree` for all local changes. Repeat `--compare-policy` to compare several proposals. The report shows additions, removals and rank changes. It also flags changes to the triggering file or the recommendation tier, even when the recommendation stays at the same rank. JSON includes the baseline and each candidate's full ordered suggestions and evidence. Affected candidates include `trigger_changes` for the old and new trigger paths or `tier_changes` for switches between `primary` and `broader`. Both use the recommended `path` and `before` and `after` values. Use `--markdown --repository-url https://github.com/OWNER/REPO` to share the comparison with linked evidence. [Click reproduction](docs/benchmark.md#compare-policies-on-a-real-branch)

## Share a review as Markdown

```sh
git whatelse --base origin/main --markdown \
  --repository-url https://github.com/OWNER/REPO > whatelse-review.md
```

The report identifies the commit used to start the history scan. For a branch review, this is the merge base. For staged and working-tree reviews, it is the recorded HEAD. Use the HTTPS web URL of a GitHub or GitHub Enterprise repository to link this commit and the supporting evidence. A `github.com` HTTPS clone URL ending in `.git` also works. Omit `--repository-url` to print full commit IDs you can look up locally. The command writes UTF-8 Markdown to standard output, ready to paste into a pull request or review note. Run `git whatelse demo --markdown` for an example.

Use `--base REF --head REF` in a review, policy comparison or `explain` to inspect a local branch, remote-tracking ref, tag or commit without checking it out. The base ref supplies the policy, and evidence starts at the two commits' merge base. JSON records the resolved commits as `review_base`, `reviewed_head` and `history_tip`. Text and Markdown show the reviewed head and history tip, and identify the comparison base when it differs from the history tip.

Review, policy comparison and `explain` JSON include `tool_version`, the effective `history_limit`, and `follow_renames`. The history limit is the maximum number of commits to scan. `eligible_commits` is the number that contributed to the scoring window.

When Git finds multiple best merge bases, the review lists the candidates and asks you to select an ancestor with `--base <chosen-ancestor>`. The selected ancestor also supplies the policy.

If both refs are available in a shallow checkout but their shared ancestor is missing locally, fetch more history from the remote. With a complete remote, run `git fetch --unshallow` and retry the review.

Committed reviews also run directly in a bare clone, for example `git -C project.git whatelse --base main --head topic`. Use `config --base REF` to inspect its committed policy or `replay --revision REF` to evaluate its history.

## Share a replay report as Markdown

```sh
git whatelse replay --compare broader --history 1200 --lookback 150 --trials 20 \
  --diagnose --top-curve 3 --top-curve 5 --details --markdown \
  --repository-url https://github.com/OWNER/REPO > whatelse-replay.md
```

The report records the requested revision name, when supplied, alongside the resolved history commit. It also records the trial sample, any eligible-trial offset from `--skip-trials`, ranking settings and recovery metrics. Use `--compare-policy` for proposed policies, or omit the comparison to share a single run.

With multiple `--compare-policy` files, the **Policy overview** puts them next to the baseline in command-line order. Compare recovered files, gains and losses, and the number of suggestions each policy would display. [Click policy overview](docs/benchmark.md#scan-several-candidate-policies)

**Co-change trade-off** marks a policy **Dominated** when another row recovers at least as many hidden paths and displays at most as many co-change suggestions, with a strict improvement on either measure. Rows on the frontier are labeled **On frontier**. Equal results share the same label.

Add `--group-trials N` to a replay comparison with `--markdown` or `--json` to compare consecutive groups of up to N evaluated trials, newest first. Both policies use the same trials in each group. The report shows recoveries, gains and losses, and displayed co-change suggestions. Trial numbering starts after the `--skip-trials` offset. JSON includes `group_trials` and a `trial_groups` array for each comparison. [Click group comparison](docs/benchmark.md#compare-recent-and-older-trials)

Add `--details` to include a collapsible **Trial details** section with each hidden path, the predictions and the training counts. In a comparison, each candidate has its own section showing where co-change recommendations gained or lost hits. Add `--diagnose` to see the status and available evidence for each hidden path. Pair evidence includes joint counts, measured confidence and lift, so the scores can be compared with the configured thresholds. The repository URL links the history revision, trial commits and any evidence commits shown in the report. [Click comparison example](docs/benchmark.md#evaluate-a-subset-of-hidden-files)

In a Markdown comparison, use `--detail-outcome changed` to show only trials where the candidate gains or loses a co-change hit. Choose `gained` or `lost` to focus on one outcome. This option includes trial details and shows how many trials matched for each candidate. Summary counts and recovery rates still cover the full sample.

Use `--detail-outcome reranked` to find trials where both policies recovered the hidden file at different positions in their co-change shortlists. The **Hidden path position** column shows baseline → candidate. [Click reranking example](docs/benchmark.md#find-shortlist-position-changes)

## Check replay comparisons in CI

```sh
git whatelse replay --revision REF --lookback 150 --trials 30 \
  --compare-policy candidate.json --min-trials 30 \
  --min-net-hits 0 --max-lost-hits 0 \
  --json > whatelse-replay.json
```

`--min-trials` requires a minimum number of evaluated trials after skipping and filtering. You can use it with a single replay, for example `git whatelse replay --trials 30 --min-trials 30 --json > whatelse-replay.json`. For comparisons, `--min-net-hits` sets the minimum for gained hits minus lost hits and accepts negative values. `--max-lost-hits` limits how many baseline hits a candidate can lose, even when it gains hits in other trials. The hit limits require `--compare` or `--compare-policy`.

When a limit is supplied, JSON includes `criteria` with the configured limits, `evaluated`, `passed`, and `failures` matching standard error. An empty or insufficient sample sets both booleans to false and skips candidate hit checks. Markdown includes the same verdict and limits. Reports without limits retain their existing format.

The command writes the report to standard output and checks the sample size before checking candidate hit limits. When you set a limit, a missed limit or an empty sample exits with status 1 and explains the result on standard error. A run that meets the configured limits exits with status 0. Invalid input or Git errors use status 2. [Click CI check example](docs/benchmark.md#check-candidate-performance-in-ci)

## Check each commit

Add the hook to `.pre-commit-config.yaml` to print the review before every commit with [pre-commit](https://pre-commit.com/).

```yaml
repos:
  - repo: https://github.com/cynkai/git-whatelse
    rev: v0.72.0
    hooks:
      - id: git-whatelse
```

The hook reviews the paths staged for the commit with the repository's `.whatelse.json`. Suggestions never block a commit. An invalid policy or a Git error stops it, and `git commit --no-verify` skips the hook once. Add options with `args`, for example `args: [--broader]`.

Without pre-commit, save this script as `.git/hooks/pre-commit` and make it executable. Git hands the hook the index the commit will record, so `git commit -a` and `git commit PATH` review exactly the committed paths.

```sh
#!/bin/sh
exec git whatelse
```

## Use in a pull request

The GitHub Action writes the same Markdown report and clickable evidence commits to the workflow run's **job summary**. It needs read access to repository contents. Fetch full history so the action can find the merge base and earlier changes.

If you're adding a new workflow, start with the [complete PR example](#review-your-first-pull-request).

### Add a step to existing CI

Set `fetch-depth: 0` on `actions/checkout` and keep your existing checkout ref. Generate one YAML step with `uv`, then paste it after checkout under the job's `steps`, matching the indentation of the other steps.

```sh
uvx --from https://github.com/cynkai/git-whatelse/releases/download/v0.72.0/git_whatelse-0.72.0-py3-none-any.whl git-whatelse init-action --print-step
```

The step reviews the event's head on `pull_request` and `merge_group`. Other events, such as `push`, skip this step and continue running the rest of the job. CI keeps its original checkout, including a GitHub test merge commit. Add `--suggestion-annotations` to the command to show notices on changed lines, or `--action-sha SHA` to pin Git Whatelse to a full commit.

Copy the following step if you prefer to add it directly.

```yaml
      - uses: cynkai/git-whatelse@v0.72.0
        id: whatelse
        if: github.event_name == 'pull_request' || github.event_name == 'merge_group'
        with:
          head: ${{ github.event.pull_request.head.sha || github.event.merge_group.head_sha }}
          require-full-history: 'true'
          summary-notice: 'true'
```

To try the Action before opening a pull request, add the [full workflow template](examples/companion-files.yml) to your default branch and open **Actions → Check companion files → Run workflow**. Select the topic branch. Leave `base` blank to compare against the repository's default branch, or enter a ref such as `origin/release`. Open the run's **Summary** to see the result.

If a shallow checkout lacks a usable base or the requested head, the Action explains how to use `fetch-depth: 0` and check the relevant ref. [GitHub checkout history options](https://github.com/actions/checkout#fetch-all-history-for-all-tags-and-branches)

When later workflow steps rely on the recommendation count or paths, set `require-full-history: 'true'` on Git Whatelse and `fetch-depth: 0` on `actions/checkout`. A shallow checkout can resolve the base while missing relevant co-change history. With this option, the Action fails before writing the summary or step outputs for any shallow checkout.

If a filtered checkout lacks the base revision's `.whatelse.json` blob, use a fresh checkout without `filter` or `sparse-checkout`. Set `use-config: 'false'` to skip shared policy when that matches your workflow. [GitHub checkout inputs](https://github.com/actions/checkout#usage)

The optional `summary-notice` input adds a completion annotation with the baseline suggestion count when set to `'true'`.

Set `broader: 'true'` under the action's `with` block to include broader suggestions, adding `broader-ranking: 'pair-confidence'` to rank them by their strongest pair, or `follow-renames: 'true'` to trace file moves. Use the target branch's [shared policy](#share-settings-with-your-team) for the whole team, or pass `history`, `top`, `min-support`, `min-confidence`, `min-lift` and `max-files` for a workflow override. For a manual workflow, set `base` to a locally available ref or commit.

Set `focus: '["src/**", "packages/ui/**"]'` under `with` to focus the Action on the changed paths matching either pattern. Use a JSON array of repository-relative patterns.

### Review a merge queue

Add `merge_group` to the workflow triggers alongside `pull_request`.

```yaml
on:
  pull_request:
  merge_group:
    types: [checks_requested]
```

In the checkout step, set `ref: ${{ github.event.pull_request.head.sha || github.event.merge_group.head_sha }}` and keep `fetch-depth: 0`. Git Whatelse uses the event's base SHA by default, so a merge queue run reviews the changes in the merge group. An explicit `base` still selects the comparison ref. [GitHub merge queue checks](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#merge_group)

### Review a checkout in a subdirectory

If the checkout step sets `path: source`, set `working-directory: source` on Git Whatelse. Use the checkout root relative to the workflow workspace. Focus patterns, candidate policy paths and suggested paths are relative to the selected repository. [GitHub checkout path examples](https://github.com/actions/checkout#checkout-multiple-repos-side-by-side)

Set the optional `head` input to review a locally available commit or ref while keeping the runner checkout in place. The Action uses the checkout's HEAD when the input is omitted. A `pull_request_target` run checks out the default branch, so there the Action reviews the pull request head, which must be available locally.

```yaml
      - uses: cynkai/git-whatelse@v0.72.0
        with:
          working-directory: source
```

For a checkout of another repository, also supply `base` from that checkout and its HTTPS `repository-url` for the evidence links.

### Preview policies in the job summary

Save a proposed policy such as `{"include-suggestions":["tests/**"]}` in `.github/whatelse-tests.json` in the checkout and pass its path to the Action.

```yaml
      - uses: cynkai/git-whatelse@v0.72.0
        id: whatelse
        with:
          compare-policies: '[".github/whatelse-tests.json"]'
```

The job summary shows the baseline and the added, removed or reordered suggestions for each file. To compare multiple proposals, list their relative paths in the order you want them shown. Each file is an independent overlay on the effective base policy and uses the same PR changes and evidence history. The existing step outputs report the baseline suggestions even when policy previews are enabled. [Supported policy settings](#compare-proposed-policy-files)

### Comment on the pull request

Set `pr-comment: 'true'` to post the review in the pull request conversation. Each workflow job keeps one comment and edits it on later runs, so the conversation shows the latest result. Before posting, the Action checks the current PR head and skips the comment if it finds a newer commit. Git Whatelse steps in the same job share that comment unless they set different `working-directory` values. The Action creates the comment when the review has suggestions or a compared policy changes them. After that, every run updates the comment, including a run with no suggestions.

```yaml
permissions:
  contents: read
  pull-requests: write
```

```yaml
      - uses: cynkai/git-whatelse@v0.72.0
        with:
          pr-comment: 'true'
```

The comment uses the workflow's `GITHUB_TOKEN`, which needs `pull-requests: write`. GitHub gives `pull_request` runs from forks a read-only token, so in a public repository the Action skips the comment for those pull requests and keeps the review in the job summary and step outputs. To comment on them as well, [relay the review](#comment-on-pull-requests-from-forks). A private repository's Actions settings can send write tokens to fork pull request workflows, so there the Action still tries. A failed comment logs a warning and does not fail the review. Runs for other events, such as `merge_group` or a manual run, skip the comment. [GitHub token permissions](https://docs.github.com/en/actions/tutorials/authenticate-with-github_token)

### Comment on pull requests from forks

Set `pr-comment: 'relay'` to comment on pull requests from forks too. Pull requests from branches in your repository still get the comment from the review workflow. For a pull request from a fork, the review workflow saves the review as a one-day workflow artifact, and a second workflow posts it with your repository's token when the run finishes.

In the `pull_request` review workflow, keep `contents: read` and add `pull-requests: write` so the review job can comment directly on PRs from branches in your repository. Fork review runs in a public repository still receive read-only tokens and use the artifact path.

```yaml
      - uses: cynkai/git-whatelse@v0.72.0
        with:
          pr-comment: 'relay'
```

Add the comment workflow to your default branch, for example as `.github/workflows/companion-files-comment.yml`. GitHub starts `workflow_run` workflows only from the default branch. Set `workflows` to the `name` of the review workflow.

```yaml
name: Comment companion files

on:
  workflow_run:
    workflows: [Check companion files]
    types: [completed]

permissions:
  actions: read
  pull-requests: write

jobs:
  comment:
    if: github.event.workflow_run.event == 'pull_request'
    runs-on: ubuntu-latest
    steps:
      - uses: cynkai/git-whatelse@v0.72.0
        with:
          pr-comment: 'relay'
```

The comment workflow does not check out or run code from the pull request. It treats the saved review as untrusted data: it accepts only the fields the comment shows, escapes every path, and posts only on the pull request whose current head is the commit and repository of the run that saved the review. The comment links that run's Summary. Pin both workflows to the same Git Whatelse release. Policy comparisons from forks stay in the job summary. [GitHub workflow_run event](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_run)

### Annotate the changed files

Set `suggestion-annotations: 'true'` to show each suggestion next to the change it came from. The Action adds a notice on the first changed line of that file, and GitHub shows it in the pull request's **Files changed** tab and on the workflow run.

```yaml
      - uses: cynkai/git-whatelse@v0.72.0
        with:
          suggestion-annotations: 'true'
```

Annotations need no token or permission, so pull requests from forks get them without the comment relay. GitHub shows a pull request run's annotations on the pull request head, so the Action takes lines from that commit, or from `GITHUB_SHA` for other events. The commit must be in the checkout: with GitHub's PR merge commit, `fetch-depth: 0` fetches the head too. When you review a different head, the suggestions remain in the job summary. GitHub keeps 10 notices from one step, so the Action annotates the top 10 suggestions, or 9 with `summary-notice`. [GitHub notice annotations](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-commands#setting-a-notice-message)

### Use suggestions in later workflow steps

The Action exposes review results as step outputs.

| Output | Value |
| --- | --- |
| `suggestion-count` | Number of suggestions as a string. |
| `suggested-paths` | JSON array of repository-relative paths in recommendation order. |
| `policy-comparison` | JSON object with `changed` and `candidates`. |
| `review-provenance` | JSON object with full commit IDs in `review_base`, `reviewed_head`, and `history_tip` (the merge base), and a `shallow` boolean. |

Use `fromJSON(steps.whatelse.outputs['review-provenance']).reviewed_head` in a later workflow step to read the exact reviewed commit, including when `head` was omitted. The same object identifies the base that supplies the policy and whether the checkout was shallow.

If the full Markdown report would exceed GitHub's 1 MiB step summary limit, the Action shows a preview of the top-ranked paths and candidate changes. Step outputs still contain all ranked paths and candidate differences. Lower `top` or split `compare-policies` across steps to see the full evidence. [GitHub step summary limits](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-commands#step-isolation-and-limits)

For a shallow checkout, the preview retains the limited-history warning. If the summary has no room for the preview, the warning appears in the step log.

If one Action invocation's output values alone exceed GitHub's 1 MiB job output budget measured in UTF-16, the Action fails before appending either report. Lower `top`, compare fewer policies, or split the policy comparisons across jobs. [GitHub composite Action output limits](https://docs.github.com/en/actions/reference/workflows-and-actions/metadata-syntax#outputs-for-composite-actions)

When the baseline has no suggestions, `suggestion-count` is `0` and `suggested-paths` is `[]`. Use the count in an `if` condition and pass the paths as data through an environment variable. The following step reads the array only when the baseline returned suggestions. [GitHub Actions step outputs](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-commands#setting-an-output-parameter)

```yaml
      - name: Read companion paths
        if: steps.whatelse.outputs['suggestion-count'] != '0'
        env:
          COMPANION_PATHS: ${{ steps.whatelse.outputs['suggested-paths'] }}
        shell: python
        run: |
          import json
          import os

          paths = json.loads(os.environ["COMPANION_PATHS"])
          print(json.dumps(paths))
```

To run a step when a proposed policy changes the shortlist, use the `changed` field. It is true when any candidate adds, removes or reorders a suggestion. The `candidates` array follows the input order. Each entry includes `comparison_policy`, `suggested_paths`, `added`, `removed` and `rank_changes`. Rank changes include `path`, `before` and `after` with positions starting at one. With no candidate policies, the output is `{"changed":false,"candidates":[]}`. [GitHub Actions JSON expressions](https://docs.github.com/en/actions/reference/workflows-and-actions/expressions#fromjson)

When a retained suggestion gets its evidence from a different changed path, that candidate also includes `trigger_changes`. A retained suggestion that switches between `primary` and `broader` is listed in `tier_changes`. Both fields appear when they have entries, each with the suggestion `path` and values `before` and `after`. The `changed` flag still tracks additions, removals and rank changes. Oversized report previews include the number of trigger and tier changes for each displayed candidate.

```yaml
      - name: Read policy changes
        if: fromJSON(steps.whatelse.outputs['policy-comparison']).changed
        env:
          WHATELSE_POLICY_COMPARISON: ${{ steps.whatelse.outputs['policy-comparison'] }}
        shell: python
        run: |
          import json
          import os

          comparison = json.loads(os.environ["WHATELSE_POLICY_COMPARISON"])
          print(json.dumps(comparison["candidates"], indent=2))
```

## Development

```sh
python3 -m unittest discover -s tests -v
python3 git-whatelse demo
python3 scripts/build_zipapp.py dist/git-whatelse.pyz
SOURCE_DATE_EPOCH="$(git log -1 --format=%ct)" uv build --wheel --out-dir dist
```

Set the distribution version in `whatelse/__init__.py`. The CLI and wheel metadata read the same version. [Setuptools dynamic version metadata](https://setuptools.pypa.io/en/stable/userguide/pyproject_config.html#dynamic-metadata)

The standalone builder preserves an existing executable if writing the new archive fails.

Build the browser demo locally with `python3 -m scripts.build_demo_site dist/demo-site`. Serve it with `python3 -m http.server --bind 127.0.0.1 --directory dist/demo-site` and open [the local demo](http://127.0.0.1:8000/). The build generates the demo data from real CLI explanations.

After publishing the release wheel, run `gh workflow run demo-site.yml --ref main` to deploy the browser demo. The deployment checks that the wheel linked by the new demo is public before publishing the site.

Build from a clean checkout to reproduce a release. The test workflow runs on pull requests, pushes to `main`, and version tags. It checks that both builds contain exactly the tracked Python modules from the checkout. On version tags, Linux uploads the tested wheel, standalone executable, and `SHA256SUMS` as `git-whatelse-release`. macOS and Windows download that same bundle, verify its checksums and version, and test the offline wheel install and standalone command. Download the artifact from the successful tag run before publishing. [GitHub CLI artifact download](https://cli.github.com/manual/gh_run_download)

The test suite uses real disposable Git repositories and the Python standard library. Contributions are welcome, especially small histories that reproduce a surprising recommendation. [Open an issue](https://github.com/cynkai/git-whatelse/issues) · [MIT license](LICENSE)
