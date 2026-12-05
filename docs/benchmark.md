# How often does broader review recover a hidden file?

Across seven public Git repositories, the default review recovered **119 of 420** hidden paths in its top three. Broader review recovered **204 of 420**. It showed more candidates, from **274** with the default to **758** with broader review. The historical-frequency baseline recovered **105 of 420** and used all **1,260** slots. Broader review previously ranked its extra candidates by pair confidence, which recovered **186 of 420** with **754** candidates. [Broader ranking](#rank-broader-suggestions-by-similar-commits)

| Repository and pinned revision | Default hits | Frequency hits | Broader hits |
| --- | ---: | ---: | ---: |
| [Pallets Click](https://github.com/pallets/click/commit/08b803cf32ceb2ae6a772c62d5da42757a897d44) | 9/60 | 13/60 | 21/60 |
| [PyPA Packaging](https://github.com/pypa/packaging/commit/1eb66ee0a5259a2f6ffb23735bf9a6757abc1e7b) | 26/60 | 5/60 | 46/60 |
| [Pallets Jinja](https://github.com/pallets/jinja/commit/5ef70112a1ff19c05324ff889dd30405b1002044) | 14/60 | 18/60 | 29/60 |
| [Requests](https://github.com/psf/requests/commit/3c7baaa05ab4aa49cc819ce3a819d260de19c157) | 10/60 | 8/60 | 25/60 |
| [GitHub CLI](https://github.com/cli/cli/commit/88e8d7abc3e5b1429f05d6902e7da61b91f23f1b) | 31/60 | 23/60 | 33/60 |
| [ripgrep](https://github.com/BurntSushi/ripgrep/commit/3e85c6c148fdce38a99ceeb9d2780dc7b03b4a4f) | 2/60 | 10/60 | 23/60 |
| [Prettier](https://github.com/prettier/prettier/commit/e881247bf79f12064ed11632d46240ccc9a51ebe) | 27/60 | 28/60 | 27/60 |

Each repository contributes its latest 60 first-parent commits touching 2–25 paths. The benchmark hides one path deterministically, using SHA-256 of the commit ID to index the sorted path list. Every trial uses the 150 first-parent commits immediately before the held-out commit. Empty changes and changes touching more than 25 paths are excluded from training. The preceding 60 eligible trials per repository formed a development set for selecting the broader rule. Both sets share repositories and can have overlapping training windows.

Broader review preserves the existing ranked results and fills unused slots. An extra candidate needs at least two joint changes with a changed path and 1.2× lift at the default lift threshold. It also needs a [similar-commit score](#rank-broader-suggestions-by-similar-commits) of at least 0.075, which measures how often it changed in earlier commits that resemble the whole change. The extra candidates are sorted by that score. Ties prefer more joint changes, then higher lift and alphabetical path order.

In one ripgrep trial, the visible edit was to `crates/globset/src/glob.rs`. The broader rule ranked the hidden `crates/globset/src/lib.rs` first with two joint changes in five edits to the trigger. The default rule's three-joint-change threshold left that trial without a suggestion. [Inspect the actual change](https://github.com/BurntSushi/ripgrep/commit/109c400704e514fdc5cd951011b7354f3ef528a1)

These tests measure recovery of a recorded edit. They do not measure whether a reviewer would find a suggestion useful. A hidden path with no prior eligible appearance still counts as a trial. The frequency baseline ranks previously observed paths by their change counts and excludes the visible paths.

Reproduce the benchmark with an installed git-whatelse CLI and enough local history.

```sh
git clone https://github.com/pallets/click.git click
git -C click whatelse replay --no-config \
  --revision 08b803cf32ceb2ae6a772c62d5da42757a897d44 \
  --history 1200 --lookback 150 --trials 60 --details --json
```

Add `--broader` for the broader results and `--skip-trials 60` for the earlier development sample. The first command reports 9 top-three hits for Click and 13 for the frequency baseline. With `--broader` it reports 21 hits. Each details row identifies the held-out commit and the raw and eligible training counts.

The source checkout can also print the three methods together. The report records the tool version, resolved history commit, sample, and training window. Add `--development` for the older sample.

```sh
python3 -m scripts.benchmark click 08b803cf32ceb2ae6a772c62d5da42757a897d44
```

## Evaluate with tracked candidates

Append `--tracked-only` to the reproduction command above. For each held-out commit, both methods filter candidates against the first parent before filling the top three. The training window, historical counts, held-out commits and hidden paths use the same rules in both runs.

| Candidate pool | Default hits | Frequency hits | Broader hits |
| --- | ---: | ---: | ---: |
| Previously observed paths | 119/420 | 105/420 | 204/420 |
| Tracked in each first parent | 119/420 | 107/420 | 206/420 |

Across the same trials, 23 hidden paths were absent from their first parent. Those trials remain part of the denominator. A file deleted by the held-out change is eligible when it existed in the first parent and has training evidence.

In the 60 Click trials, ordinary broader replay suggested 30 paths that were absent from the relevant first parent. Tracked-only broader replay suggested zero such paths. For example, `CHANGES.rst` appeared first in the ordinary broader suggestions for a change whose hidden path was `CHANGES.md`. The filtered output included `CHANGES.md` and excluded the retired path. [Held-out commit](https://github.com/pallets/click/commit/ac0e297ec2d7d78455a7d18ce306996e668c4a85)

## Evaluate exact renames

Add `--follow-renames` to project each earlier training window onto the paths that existed just before its held-out commit. It implies `--tracked-only`. The held-out commit and any later commits contribute no rename evidence. Exact moves within the window connect earlier file names. A move-only record contributes no co-change score.

| Training path identity, same tracked candidate rule | Default hits | Frequency hits | Broader hits |
| --- | ---: | ---: | ---: |
| Literal paths | 119/420 | 107/420 | 206/420 |
| Earlier exact renames | 121/420 | 107/420 | 207/420 |

The 420 held-out commits and hidden paths match across both runs. All measured hit differences occurred in Requests in this sample.

One earlier PyPA Packaging trial shows the mechanism. The hidden `src/packaging/_parser.py` had moved from `packaging/_parser.py`. Tracked replay omitted it. Rename-aware broader replay recovered it at rank one, using only moves preceding the hidden change. [Held-out commit](https://github.com/pypa/packaging/commit/08d8af08fdf9bac223d3af22a1ace16356e3f643) · [Exact move](https://github.com/pypa/packaging/commit/df5f9dcbbfe797bbf23691c370348b18531ad7bd)

```sh
git clone https://github.com/pypa/packaging.git packaging
git -C packaging whatelse replay --no-config --broader --follow-renames \
  --revision 08d8af08fdf9bac223d3af22a1ace16356e3f643 \
  --history 151 --lookback 150 --trials 1 --details --json
```

Use `--tracked-only` in place of `--follow-renames` to compare the same hidden file using literal paths.

## Compare one setting at a time

The comparison command pairs every trial by commit, hidden file, visible paths and training depth.

| Setting changed | Baseline hits | Variant hits | Gained | Lost | Suggestions displayed |
| --- | ---: | ---: | ---: | ---: | ---: |
| Broader suggestions | 119/420 | 204/420 | 85 | 0 | 274 → 758 |
| Tracked candidates, with broader suggestions | 204/420 | 206/420 | 2 | 0 | 758 → 745 |
| Exact renames, with broader and tracked candidates | 206/420 | 207/420 | 1 | 0 | 745 → 747 |

These are paired outcomes for the pinned public sample above. Suggestion totals count displayed entries across trials, including repeats. The evaluation observes whether a prediction contains one hidden path. It does not measure how useful each other suggestion is to a reviewer.

For example, run the first comparison on Click.

```sh
git -C click whatelse replay --compare broader --no-config \
  --revision 08b803cf32ceb2ae6a772c62d5da42757a897d44 \
  --history 1200 --lookback 150 --trials 60 --details --json
```

Use `--compare tracked-only --broader` or `--compare follow-renames --broader` for the other rows.

## Rank broader suggestions by similar commits

Broader review ranks its extra candidates by similar earlier commits. `--broader-ranking pair-confidence` restores the earlier rule, which judges each candidate by its strongest pair with one changed path. Default recommendations come first under both rankings. An extra candidate needs two joint changes with a changed path and the lift threshold under both.

The pair rule asks whether one changed path predicts the candidate. The similar-commit score asks how often the candidate changed in earlier commits that resemble the whole change. Each eligible commit that touched a changed path counts once. Its weight is the number of changed paths it touched, squared, divided by the number of paths in that commit. A candidate's score is its share of the total weight, plus one more commit's weight at the candidate's overall change rate to temper small samples. Extra candidates need a score of at least 0.075 instead of 20% pair confidence and are sorted by score. In a focused review, or a replay with `--focus-triggers`, only the matching changed paths count.

The weighting and the 0.075 floor were chosen on the 420 development trials before the 420 held-out trials were scored. On the development trials the similar-commit ranking recovered 200 hidden files instead of 181, with 761 suggestions under each ranking.

| Repository | Pair-confidence hits | Similar-commit hits | Gained | Lost | Suggestions displayed |
| --- | ---: | ---: | ---: | ---: | ---: |
| Pallets Click | 18/60 | 21/60 | 3 | 0 | 163 → 166 |
| PyPA Packaging | 43/60 | 46/60 | 4 | 1 | 131 → 133 |
| Pallets Jinja | 30/60 | 29/60 | 4 | 5 | 141 → 136 |
| Requests | 20/60 | 25/60 | 6 | 1 | 103 → 106 |
| GitHub CLI | 32/60 | 33/60 | 1 | 0 | 75 → 73 |
| ripgrep | 16/60 | 23/60 | 7 | 0 | 83 → 98 |
| Prettier | 27/60 | 27/60 | 0 | 0 | 58 → 46 |
| All seven | 186/420 | 204/420 | 25 | 7 | 754 → 758 |

With tracked candidates the totals are 189 and 206 of 420. With exact renames as well they are 191 and 207. Jinja lost one hit net.

In one ripgrep trial the visible edit touched `CHANGELOG.md` and `crates/ignore/src/walk.rs`. The hidden `crates/ignore/src/dir.rs` changed in 3 of the 29 earlier commits that edited `CHANGELOG.md`, so its 10% pair confidence missed the pair rule's 20% floor. Those three commits touched two, three and six paths, and the six-path commit also changed `walk.rs`. The file scored 0.085 and ranked second, after `tests/regression.rs`, which both rankings suggested first. [Held-out commit](https://github.com/BurntSushi/ripgrep/commit/68b3c9e0d95950cfc835fb07924457919a4ec07d)

### Check on five more repositories

The similar-commit ranking became the default after a second check on five repositories that played no part in choosing it. The weighting and floor stayed unchanged. Each repository contributed 120 trials: the held-out and development samples described above. The criteria were fixed before the run. Gained hits had to exceed lost hits with a one-sided sign test below p = 0.05, no repository could lose more than three hits net, and suggestions could grow by at most 10%.

| Repository and pinned revision | Pair-confidence hits | Similar-commit hits | Gained | Lost | Suggestions displayed |
| --- | ---: | ---: | ---: | ---: | ---: |
| [pytest](https://github.com/pytest-dev/pytest/commit/f0b067d1921ab1fcb96aa484aa9ce0574e1fe8c0) | 24/120 | 21/120 | 0 | 3 | 203 → 217 |
| [fzf](https://github.com/junegunn/fzf/commit/4ed1e6e8ce1d92845c2639cd7a6c7d8246f46238) | 50/120 | 55/120 | 5 | 0 | 274 → 273 |
| [bat](https://github.com/sharkdp/bat/commit/384e666778651a82d18f896698b2983ecdcf054a) | 58/120 | 60/120 | 3 | 1 | 220 → 266 |
| [Express](https://github.com/expressjs/express/commit/43fca52d28a422c8be48fd489cbd4f2d6152bab6) | 76/120 | 78/120 | 2 | 0 | 230 → 215 |
| [jq](https://github.com/jqlang/jq/commit/2b0e51cfb1cc8b6608c0caf4aab299944317a99f) | 44/120 | 52/120 | 9 | 1 | 231 → 262 |
| All five | 252/600 | 266/600 | 19 | 5 | 1,158 → 1,233 |

The ranking met all three criteria. It gained 19 hits and lost 5 (p = 0.0033), and suggestions grew by 6.5%. Pytest lost three hits net, the most allowed. In each pytest loss the hidden file moved from third to fourth place.

Compare the earlier rule with the default on the same trials to reproduce a row.

```sh
printf '%s\n' '{"broader-ranking":"pair-confidence"}' > pair-confidence.json
git -C click whatelse replay --no-config --broader \
  --compare-policy "$PWD/pair-confidence.json" \
  --revision 08b803cf32ceb2ae6a772c62d5da42757a897d44 \
  --history 1200 --lookback 150 --trials 60 --details --json
```

The command uses the default ranking as its baseline, so the gained hits in these tables appear as lost hits in its output. Add `--skip-trials 60` for the development sample, or `--tracked-only` or `--follow-renames` for the other candidate pools. Add `--diagnose` to see each hidden file's rank and evidence under both rankings, including the similarity score and its floor on the similar-commit side. For a change in your working tree, `git whatelse explain PATH --broader` prints the candidate's score.

## Compare recommendation limits

The same 60 Click trials show how recovery and list length change as more slots are available. This run uses broader suggestions and tracked candidates for every limit.

| Limit | Co-change hits | Co-change suggestions | Frequency hits | Frequency suggestions |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 15/60 | 58 | 8/60 | 60 |
| 2 | 20/60 | 113 | 11/60 | 120 |
| 3 | 22/60 | 164 | 15/60 | 180 |
| 5 | 27/60 | 244 | 18/60 | 300 |
| 10 | 27/60 | 322 | 29/60 | 600 |

Going from a limit of two to three recovered two more files and displayed 51 more suggestions on this sample. Going from five to ten recovered none. Suggestions count each displayed entry across trials, including repeats.

```sh
git -C click whatelse replay --no-config \
  --revision 08b803cf32ceb2ae6a772c62d5da42757a897d44 \
  --history 1200 --lookback 150 --trials 60 --broader --tracked-only \
  --top-curve 1 --top-curve 2 --top-curve 3 --top-curve 5 --top-curve 10
```

## Compare a proposed ranking policy

The baseline below uses broader suggestions and tracked candidates with the default top three and minimum confidence of 0.60. Each candidate JSON overrides one setting. All four policies use the same 420 held-out commits, hidden paths and training windows.

| Candidate override | Baseline hits | Variant hits | Gained | Lost | Suggestions displayed |
| --- | ---: | ---: | ---: | ---: | ---: |
| `{"top":5}` | 206/420 | 217/420 | 11 | 0 | 745 → 993 |
| `{"min-confidence":0.55}` | 206/420 | 206/420 | 1 | 1 | 745 → 745 |
| `{"top":2}` | 206/420 | 190/420 | 0 | 16 | 745 → 567 |

Both changes at 0.55 were in Jinja. In the lost trial, the visible edit touched only `setup.cfg`. At 0.60, `.pre-commit-config.yaml` was the second broader suggestion, with 4 of 7 joint edits (57%). At 0.55 it entered the primary ranking in fifth place, behind four files with stronger pairs. In the gained trial, `CHANGES.rst` changed in 9 of 16 earlier edits to `src/jinja2/environment.py` (56%). Its similar-commit score missed the broader floor, and at 0.55 it qualified for the primary ranking in second place. [Lost trial](https://github.com/pallets/jinja/commit/b2b41c0c6d3b3ac95c9d911043f2dd1a7e3e1c63) · [Gained trial](https://github.com/pallets/jinja/commit/a0dd7753d082f8fe6c3225bb3e51de0bbd6fb7e8)

```sh
git clone https://github.com/pallets/jinja.git jinja
printf '%s\n' '{"top":5}' > top-five.json
printf '%s\n' '{"min-confidence":0.55}' > confidence-55.json
printf '%s\n' '{"top":2}' > top-two.json
git -C jinja whatelse replay --no-config \
  --compare-policy "$PWD/top-five.json" \
  --compare-policy "$PWD/confidence-55.json" \
  --compare-policy "$PWD/top-two.json" \
  --revision 5ef70112a1ff19c05324ff889dd30405b1002044 \
  --history 1200 --lookback 150 --trials 60 --broader --tracked-only --details --json
```

For Jinja, the baseline recovers 29 hidden paths and displays 132 suggestions. The three candidates recover 30, 29 and 27, and display 197, 132 and 95 suggestions, respectively. Run the command for the other pinned repositories above to reproduce the full sample.

## Compare policies on a real branch

The pinned Click change below yields these top-three suggestions with broader review. Both runs use the same source triggers and earlier history.

| Position | Baseline | Test-only policy |
| ---: | --- | --- |
| 1 | `src/click/termui.py` | `tests/test_termui.py` |
| 2 | `tests/test_termui.py` | — |
| 3 | `src/click/types.py` | — |

Two source files leave and `tests/test_termui.py` moves from second to first. No other test qualifies, so the test-only policy shows one suggestion. With `--broader-ranking pair-confidence`, `tests/test_testing.py` and `tests/test_utils/test_make_default_short_help.py` fill the open slots, each with 2 of 10 joint edits with `src/click/utils.py`.

```sh
git -C click switch --detach 08b803cf32ceb2ae6a772c62d5da42757a897d44
printf '%s\n' '{"include-suggestions":["tests/**"]}' > tests-only.json
git -C click whatelse --no-config \
  --base e38188e9e205005d5af5f9e59df51904c984586a \
  --history 150 --broader --focus 'src/click/**' --top 3 \
  --compare-policy "$PWD/tests-only.json"
```

## Focus replay on visible paths

On the pinned Click revision, broader suggestions with tracked candidates give these results when each command selects up to 30 matching trials.

| Visible path pattern | Trials | Hidden file in top 3 | Suggestions displayed |
| --- | ---: | ---: | ---: |
| `src/click/**` | 30 | 12 | 88 |
| `tests/**` | 30 | 9 | 84 |

```sh
git -C click whatelse replay --no-config \
  --revision 08b803cf32ceb2ae6a772c62d5da42757a897d44 \
  --history 1200 --lookback 150 --trials 30 --broader --tracked-only \
  --focus 'src/click/**' --details --json
```

Use `--focus 'tests/**'` in the same command for the second row. The samples share 23 of their 30 trials. For a paired comparison, choose a shared focus and add an option such as `--compare-policy candidate.json`, with the file path relative to the command's working directory.

## Evaluate a subset of hidden files

On the pinned Click revision, the table compares the baseline with a test-only candidate policy on the newest 30 trials that hide a path under `tests/`. Both use broader suggestions, tracked candidates and a top-three limit.

| Policy | Hidden test in top 3 | Trials with suggestions | Suggestions displayed |
| --- | ---: | ---: | ---: |
| Baseline | 14/30 | 29/30 | 85 |
| Only suggest `tests/**` | 16/30 | 26/30 | 58 |

The test-only policy recovered two additional hidden tests on this sample.

```sh
printf '%s\n' '{"include-suggestions":["tests/**"]}' > tests-only.json
git -C click whatelse replay --no-config \
  --revision 08b803cf32ceb2ae6a772c62d5da42757a897d44 \
  --history 1200 --lookback 150 --trials 30 --broader --tracked-only \
  --hidden-path 'tests/**' --compare-policy "$PWD/tests-only.json" --details --json
```

Add `--focus 'src/click/**'` to require a visible source edit as well. Replay selects the newest trials that satisfy both conditions, using the original hidden path and training window for every trial.

To share these results in a PR, keep `--details` and replace `--json` with `--markdown --repository-url https://github.com/pallets/click`. Open **Trial details** and look for **Gained** to see the two hidden files and their trial commits. Add `--diagnose` to see the ranks and evidence discussed below.

To show just those two trials, replace `--details --json` with `--markdown --detail-outcome gained --repository-url https://github.com/pallets/click`. The section shows two of the 30 trials, while the comparison still reports recovery across all 30.

### Explain the two gained hits

Add `--diagnose` to the test-only comparison above. Three hidden tests qualified for ranking on the baseline and fell outside the top three. The test-only policy recovered two of those three. Both policies missed eight tests below the enabled thresholds and three with no joint edits with a visible path. One other test was unseen in eligible training history, and one was absent from its trial's first parent.

The comparison's `baseline_diagnostics` and `variant_diagnostics` give the counts. With `--details --json`, the two gained rows have `baseline_hidden_status` of `outside_top` and `variant_hidden_status` of `recommended`.

The evidence on those two rows shows how far each test moved before the three-slot limit was applied.

| Trial commit | Hidden test | Baseline rank | Test-only rank |
| --- | --- | ---: | ---: |
| [fdb65f480971](https://github.com/pallets/click/commit/fdb65f4809719580436acb067410cec64433e5de) | `tests/test_termui.py` | 4 | 2 |
| [63ea71f9b054](https://github.com/pallets/click/commit/63ea71f9b0544b7c4ba21385a1164a7b29b17e42) | `tests/test_termui.py` | 5 | 2 |

In a trial that still missed `tests/test_deprecations.py`, the closest trigger was `tests/test_testing.py`. That pair co-changed once across six earlier edits to the trigger, so it missed both minimum support and minimum confidence. Its evidence includes the earlier joint-edit commit. [Held-out trial](https://github.com/pallets/click/commit/cfa01eeb7894a408af70b29d28c0b24f8680f9fb) · [Joint-edit commit](https://github.com/pallets/click/commit/333c28d79cd982990ee98eef61ec20ab1a4f38ba)

### Find shortlist position changes

Both policies recovered the hidden file in 14 of the 30 trials above. The test-only policy moved it up the displayed shortlist in 7 of those 14 trials. In one trial, `tests/test_options.py` moved from third to first. [Held-out trial](https://github.com/pallets/click/commit/c096a10e8b59e48f77c65372a9c17f8226c128c5)

Replace `--details --json` in the comparison above with `--markdown --detail-outcome reranked --repository-url https://github.com/pallets/click`. The **Hidden path position** column shows the baseline and candidate positions in the displayed co-change shortlists.

### Scan several candidate policies

The Markdown comparison starts with a **Policy overview** when you supply multiple candidates. On the same 30 Click trials, the test-only policy adds two hits and shows 27 fewer co-change suggestions. Increasing the limit to five also adds two hits and shows 50 more suggestions. Lowering it to two loses two hits and shows 28 fewer suggestions.

The **Co-change trade-off** column marks the baseline and top-five policy **Dominated** because the test-only policy gets at least as many hits with fewer suggestions. The top-two and test-only policies are both **On frontier**. They show 57 and 58 suggestions for 12 and 16 hits, respectively.

```sh
printf '%s\n' '{"include-suggestions":["tests/**"]}' > tests-only.json
printf '%s\n' '{"top":5}' > top-five.json
printf '%s\n' '{"top":2}' > top-two.json
git -C click whatelse replay --no-config \
  --revision 08b803cf32ceb2ae6a772c62d5da42757a897d44 \
  --history 1200 --lookback 150 --trials 30 --broader --tracked-only \
  --hidden-path 'tests/**' --compare-policy "$PWD/tests-only.json" \
  --compare-policy "$PWD/top-five.json" --compare-policy "$PWD/top-two.json" \
  --markdown --repository-url https://github.com/pallets/click
```

### Compare recent and older trials

Add `--group-trials 10` to the multi-policy Markdown comparison above to break down the same sample by age. The test-only policy recovers one additional file in each of the two newer groups of 10. The top-two policy loses one hit in each of the two older groups.

| Eligible trials, newest first | Baseline hits | Test-only hits | Top-two hits |
| --- | ---: | ---: | ---: |
| 1–10 | 4/10 | 5/10 | 4/10 |
| 11–20 | 4/10 | 5/10 | 3/10 |
| 21–30 | 6/10 | 6/10 | 5/10 |

The groups use the selected trials after the path filters and skip offset. Each trial uses its original training window. Use `--json` for group totals in `trial_groups`.

### Check candidate performance in CI

Add `--min-net-hits 0 --max-lost-hits 0` to the same Click comparison. The test-only and top-five policies pass. The top-two policy fails both limits because it loses two baseline hits and gains zero. When all three candidates are supplied, the command exits with status 1 after writing the report.

Use `--min-net-hits -2 --max-lost-hits 2` with the same comparison to allow that result. The thresholds are inclusive.

Add `--min-trials 30` to require all 30 evaluated trials. With `--history 160 --lookback 150` on the same Click comparison, only two trials match the hidden-path filter and have a full training window. The report shows the two evaluated trials and the command exits with status 1.
