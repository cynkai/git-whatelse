# Git Whatelse Launch Kit

Last audited: 2026-12-23 (repository baseline: `main` at `e3314cd`, latest release `v0.79.0`).

This kit is an internal working document for a four-week open source launch. It uses only facts present in this repository, the published `v0.79.0` release, and the public GitHub metadata checked on 2026-12-23. Anything that has not been verified is marked **미검증**. Public posting, announcements, or repository setting changes require maintainer approval.

## 1. Positioning

- **One-line pitch:** Git Whatelse finds the tests, docs, and changelogs you may have missed by using your local Git history to suggest files that tend to change with your diff.
- **Who it is for:** developers who review pull requests, maintainers who want a lightweight companion check, and teams that already use Git, pre-commit, or GitHub Actions.
- **What makes it different:** it is offline, dependency-free, evidence-first (it shows joint-edit counts, confidence, lift, and evidence commits), and it is not a linter or a blocking gate.
- **What it is not:** it does not understand source code semantically, does not guarantee that a suggested file should change, and does not measure review quality. The benchmark measures recovery of files that were actually recorded in earlier commits.
- **Links:** [repository](https://github.com/cynkai/git-whatelse), [browser demo](https://cynkai.github.io/git-whatelse/), [420-trial replay guide](https://cynkai.github.io/git-whatelse/replay.html), [Marketplace listing](https://github.com/marketplace/actions/git-whatelse). The Marketplace URL in the README returned HTTP 200 on 2026-12-23; listing copy and traffic are **미검증**.

### Verified facts to reuse

| Claim | Evidence in repository |
| --- | --- |
| Current version is `v0.79.0`, released 2026-12-15 | `whatelse/__init__.py`, GitHub Releases |
| MIT license | `LICENSE`, GitHub repository metadata |
| Python 3.10+ and Git 2.31+ for the standalone CLI | `README.md`, `pyproject.toml` |
| No runtime Python dependencies | `pyproject.toml`, wheel metadata verification |
| CLI review, explain, replay, policy comparison, Markdown, JSON | `README.md`, `docs/benchmark.md`, `whatelse/` |
| pre-commit hook and composite GitHub Action | `.pre-commit-hooks.yaml`, `action.yml`, `.github/workflows/test.yml` |
| Browser demo and 420-trial replay guide | `demo-site/`, `docs/parser-history.png`, `docs/benchmark.md` |
| Default top-3 recovery: 119/420 hidden paths | `docs/benchmark.md`, `README.md` |
| Broader top-3 recovery: 204/420 hidden paths | `docs/benchmark.md`, `README.md` |
| Frequency baseline top-3 recovery: 105/420 hidden paths | `docs/benchmark.md` |
| Default displayed 274 suggestions; broader 758; frequency 1,260 | `docs/benchmark.md` |
| Benchmark covers 7 public repositories, 420 trials, pinned revisions | `docs/benchmark.md` |
| Retrospective benchmark, not a review-quality measure | `docs/benchmark.md`, `README.md` |
| Local test baseline: 569 tests passed on 2026-12-23 | `python3 -m unittest discover -s tests` before launch changes |

**미검증 / not yet available:**
- A recorded demo GIF or video (the repository currently has a static hero image, `docs/parser-history.png`).
- Star, fork, download, or conversion targets beyond the current baseline.
- Marketplace search ranking or conversion traffic.
- Crash/error rates from real-world repositories outside the seven benchmark repositories and repository tests.
- Performance timings on very large monorepos.

## 2. Four-week launch calendar

Dates are relative to the public launch. Keep one primary channel per day and reply to comments during the first 24 hours. Do not post the same text to every community; adapt it to each channel's rules.

### Week 1 — Prepare and open the conversation

| Day | Work | Owner | Done when |
| --- | --- | --- | --- |
| D-7 | Merge launch-readiness PR after review; confirm `v0.79.0` links in README/README.ko resolve | Maintainer | PR merged, links checked |
| D-6 | Record the demo GIF from the local demo site (see shot list below); replace or accompany the static hero if approved | Maintainer | GIF saved under `docs/` and embedded |
| D-5 | Verify install paths in a clean environment: `uv tool install` wheel, standalone `.pyz`, `uvx`, pre-commit | Maintainer | Commands in README reproduce |
| D-4 | Publish a short "launch coming" note on X/LinkedIn with the hero image and one evidence-backed example | Maintainer | Posts published |
| D-3 | Prepare Show HN, GeekNews, and Reddit drafts; check each community's self-promotion rules | Maintainer | Drafts reviewed |
| D-2 | Open a Product Hunt "upcoming" page if the maintainer wants a Product Hunt launch | Maintainer | Page live or explicitly skipped |
| D-1 | Final read-through of README, issue templates, pinned release, and response plan | Maintainer | Checklist complete |

### Week 2 — Developer channels

| Day | Channel | Goal |
| --- | --- | --- |
| D0 | GeekNews (Korean) | Reach Korean developers with the problem-first story and a reproducible Click example |
| D1 | Show HN (English) | Invite technical scrutiny of the co-change method, benchmark, and limitations |
| D2 | X thread (English, optional Korean reply) | Show the 10-second demo, evidence, and GitHub Action in a compact thread |
| D3 | Reply and triage | Answer questions, label issues, collect missing-use-case feedback |
| D4 | Reddit (one relevant community at a time) | Share a technical explanation, not a drive-by link; follow subreddit rules |
| D5–D6 | Quiet follow-up | Fix any documentation friction found in comments; avoid reposting the same link |

### Week 3 — Product and workflow channels

| Day | Channel | Goal |
| --- | --- | --- |
| D7–D8 | Product Hunt launch | Explain the review workflow and link the demo; ask for feedback, not vote-begging |
| D9 | LinkedIn | Reach engineering managers and maintainers with the "missing companion changes" framing |
| D10 | X follow-up | Share one new real example or a clarified limitation from feedback |
| D11–D12 | Contribution push | Label starter issues, invite reproduction histories and workflow examples |
| D13–D14 | Review metrics | Compare channel results and decide what to double down on |

### Week 4 — Sustain and learn

| Day | Work | Goal |
| --- | --- | --- |
| D15–D17 | Ship small follow-ups from launch feedback (docs, edge cases, examples) | Show the project is maintained |
| D18–D20 | Publish a short "what we learned" note with verified numbers only | Build trust and invite contributors |
| D21–D23 | Community replies, issue triage, and next-release planning | Convert attention into useful issues and PRs |
| D24–D28 | Retrospective against the metrics table and update this kit | Decide whether a second wave is justified |

## 3. Headline options

1. **English:** "Find the tests, docs, and changelogs your PR missed — from your own Git history."
   **Korean:** "PR에서 빠뜨린 테스트·문서·체인지로그를 내 Git 이력에서 찾아줍니다."
2. **English:** "The parser changed. What else? Git Whatelse ranks companion files with evidence from earlier commits."
   **Korean:** "파서가 바뀌었습니다. 또 무엇을 바꿔야 할까요? Git Whatelse가 이전 커밋 근거로 함께 볼 파일을 추천합니다."
3. **English:** "Offline, dependency-free code review companion: what usually changes with this diff?"
   **Korean:** "오프라인·무의존성 리뷰 도우미: 이 diff와 함께 보통 바뀌는 파일은 무엇일까요?"

## 4. Channel drafts

All drafts are starting points. Replace placeholder context and verify links before posting. Do not add stars, users, or benchmark numbers that are not in the repository.

### Show HN (English)

**Title:** Show HN: Git Whatelse – find missed tests and docs from Git history

**Body:**

Hi HN,

I built Git Whatelse, an open source CLI and GitHub Action that looks at your local Git history and suggests files that often change together with your diff — tests, docs, changelogs, or anything else with co-change evidence.

The problem I kept running into in code review: a source edit lands without its test or changelog, and a linter cannot tell you what is missing because nothing is syntactically wrong. Git history does give a clue: if `src/parser.py` and `tests/test_parser.py` changed together in 4 of the last 5 parser edits, that test is worth checking.

What it does:
- Reviews staged, working-tree, or branch diffs and prints ranked suggestions with confidence, lift, and evidence commit IDs.
- Runs offline with Python 3.10+ and Git 2.31+, with no runtime Python dependencies and no API key for local review.
- Ships as a GitHub Action (job summary, optional PR comment, changed-line notices), a pre-commit hook, and a standalone `.pyz`.
- Includes `explain` to show why a path was or was not suggested, plus replay/policy comparison commands.

One thing I want to be clear about: this is advisory, not a gate. On a retrospective replay of 420 changes across seven public repositories, the default rule recovered 119 hidden paths in its top three and the broader mode recovered 204. Frequency alone recovered 105. Those numbers measure recovery of recorded edits, not whether a suggestion is useful in review, and young repos or shallow clones may get no suggestions.

Demo and benchmark method: https://cynkai.github.io/git-whatelse/ and https://github.com/cynkai/git-whatelse/blob/main/docs/benchmark.md

I would especially value feedback on the ranking rules, the false-positive cases you would want surfaced, and whether the default thresholds feel right in real repositories. MIT licensed.

### GeekNews (Korean)

**제목:** PR에서 빠뜨린 테스트·문서를 Git 이력으로 찾아주는 오픈소스 도구

**본문:**

안녕하세요. Git Whatelse라는 오픈소스 개발자 도구를 만들어 공유합니다.

PR을 리뷰하다 보면 소스 코드는 바뀌었는데 테스트나 변경 기록이 빠진 경우가 종종 있습니다. 린터는 문법 오류를 잡아주지만 "이 파일과 함께 보통 바뀌던 파일"은 알려주지 않습니다. Git Whatelse는 로컬 Git 이력에서 파일들의 공동 변경 통계를 계산해, 이번 diff와 함께 확인할 만한 파일을 근거 커밋과 함께 제안합니다.

- 스테이징·워킹 트리·브랜치 diff를 검토하고, 추천 이유를 `explain`으로 확인할 수 있습니다.
- Python 3.10+와 Git 2.31+만 있으면 되고, 로컬 검토에는 API 키가 필요 없습니다. 런타임 의존성도 없습니다.
- GitHub Action(작업 요약, 선택적 PR 댓글, 변경 줄 알림), pre-commit 훅, 단일 실행 파일 `.pyz`를 제공합니다.
- 공개 저장소 7곳의 과거 변경 420건을 재생한 리플레이에서 기본 규칙은 상위 3개 안에 숨긴 파일 119개를, 확장 모드는 204개를 찾았습니다. 빈도 기준은 105개였습니다. 다만 이는 기록된 변경을 되찾은 비율이며, 실제 리뷰에서 추천이 유용한지까지 측정한 것은 아닙니다.

추천은 참고용이며 커밋을 막지 않습니다. 저장소 이력이 짧거나 얕은 clone에서는 추천이 없을 수 있습니다.

브라우저 데모: https://cynkai.github.io/git-whatelse/
저장소와 벤치마크 방법: https://github.com/cynkai/git-whatelse

실제 저장소에서의 오탐/미탐 경험과 기본 기준값에 대한 의견을 듣고 싶습니다. MIT 라이선스입니다.

### Reddit (English, adapt per subreddit)

**Suggested communities:** r/Python, r/git, r/opensource. Check each community's self-promotion rules and post one at a time. Prefer a text post with the demo link in the body.

**Title:** Git Whatelse: a local CLI that suggests tests/docs you may have missed, based on Git co-change history

**Body:**

I released Git Whatelse, an MIT-licensed CLI and GitHub Action for a narrow review problem: finding companion files that tend to change with a diff.

It reads local Git metadata, looks back through earlier commits, and ranks files that co-changed with the paths you touched. For example, in the repo's demo, staging only `src/parser.py` ranks `tests/test_parser.py` first because they changed together in 4 of 5 earlier parser edits (80% confidence, 2.00× lift). Each suggestion includes evidence commit IDs.

It runs offline with only Python 3.10+ and Git 2.31+ (no runtime dependencies, no API key), and also works as a pre-commit hook or a composite GitHub Action. There is a browser demo and a public 420-trial retrospective replay across seven open source repositories: 119/420 top-3 recovery for the default rule, 204/420 with broader suggestions, and 105/420 for a frequency baseline. The benchmark measures recovery of recorded edits, not review quality, and it is not a claim that every suggestion is right.

Links:
- Demo: https://cynkai.github.io/git-whatelse/
- Repo: https://github.com/cynkai/git-whatelse
- Benchmark method: https://github.com/cynkai/git-whatelse/blob/main/docs/benchmark.md

I would be interested in feedback on the defaults, cases where co-change suggestions are noisy, and whether `explain` gives enough context for a reviewer.

### X (English thread)

**Post 1:**
The parser changed. What else should change with it?

Git Whatelse is an offline CLI that finds tests, docs, and changelogs that tend to change with your diff — with evidence from your local Git history.

Demo: https://cynkai.github.io/git-whatelse/

**Post 2:**
In the demo, only `src/parser.py` is staged.

`tests/test_parser.py` changed with it in 4 of 5 earlier parser edits (80%), 2.00× its usual frequency.

Git Whatelse ranks it first and shows the evidence commits.

**Post 3:**
It is not just a CLI:
- GitHub Action with job summary, optional PR comment, and changed-line notices
- pre-commit hook
- `explain` to see why a file was or was not suggested
- replay and policy comparisons on the same trials

**Post 4:**
Offline. No runtime dependencies. Python 3.10+ and Git 2.31+. MIT.

On a retrospective 420-change replay across 7 public repos: 119/420 top-3 recovery by default, 204/420 with broader suggestions, 105/420 for frequency alone.

Those are recovery numbers, not review-quality scores.

**Post 5:**
Repo and method:
https://github.com/cynkai/git-whatelse

Feedback welcome — especially noisy suggestions and default threshold choices.

### LinkedIn (English)

**Post:**

Most code review tools check whether the diff is valid. Fewer ask a simpler question: what else usually changes with this file?

Git Whatelse is an MIT-licensed open source CLI and GitHub Action that uses local Git history to suggest companion files for a change — tests, docs, changelogs, and other files with co-change evidence. Each suggestion shows joint-edit counts, confidence, lift, and evidence commits.

It is intentionally lightweight:
- Runs offline with Python 3.10+ and Git 2.31+, with no runtime dependencies.
- Works for staged, working-tree, and branch reviews, as a pre-commit hook, or inside GitHub Actions.
- Does not edit files or block a pull request; suggestions are advisory.

The public demo includes a 420-trial retrospective replay across seven open source projects. The default rule recovered 119 of 420 hidden paths in its top three, broader suggestions recovered 204, and a frequency baseline recovered 105. That measures recovery of recorded edits, not whether a suggestion was useful to a reviewer, and history-dependent tools can miss in shallow or young repositories.

Try the demo: https://cynkai.github.io/git-whatelse/
Repository: https://github.com/cynkai/git-whatelse

If your team reviews many small dependency or config changes, I would like to hear which companion checks you would actually want surfaced.

### Product Hunt (English)

**Tagline:** Find missed tests and changelogs from your Git history

**Short description:** Git Whatelse is an offline CLI and GitHub Action that suggests companion files for your diff using co-change evidence from local Git history.

**Maker comment (first comment):**

Hi Product Hunt! Git Whatelse started from a review habit: a source file changes, tests or changelogs do not, and nothing in the diff looks wrong. Git history can show which files usually change together. Git Whatelse surfaces those files with confidence, lift, and evidence commits, while staying advisory and offline.

You can try the browser demo without installing anything, install the CLI with one `uv` command, or add the GitHub Action to a repository. It is MIT licensed and has no runtime Python dependencies. The 420-trial replay in the demo is retrospective: it measures how often a recorded companion file was recovered, not whether each suggestion is useful. Feedback on the defaults and false positives is very welcome.

**Gallery suggestions:** hero image `docs/parser-history.png`, screenshot of the browser demo result, screenshot of the Action job summary, and a short GIF of `git whatelse demo` (to be recorded).

## 5. Demo GIF shot list

The repository has `docs/parser-history.png`, but no GIF yet. Record a short 15–25 second silent loop at 1280×720 or 1200×675 and keep the terminal font large enough for mobile.

1. **Hook (0–2s):** Terminal prompt inside a temporary directory: `git whatelse demo` (or the browser demo hero). Caption: "The parser changed. What else?"
2. **Evidence (2–7s):** Show the staged parser edit and the ranked `tests/test_parser.py` suggestion with "4/5 commits (80%)" and "2.00× baseline" visible. Keep the evidence commit IDs readable.
3. **Browser scenario switch (7–12s):** On https://cynkai.github.io/git-whatelse/, switch **Parser only** → **Parser and test** → **90% confidence minimum**. Show the status change: recommendation, already changed, below threshold.
4. **Replay proof (12–17s):** Open https://cynkai.github.io/git-whatelse/replay.html, show the 420-trial count and one trial with the expanded reproduction section. Do not claim review quality; caption it as retrospective recovery.
5. **GitHub Action (17–22s):** Show the job summary from a real run or the workflow setup panel, then a suggested file opening at the reviewed commit. Use only public repo content; the README links to a real PR review in PR #70 and PR #96 for reference, and the recording should be re-checked before publishing.
6. **End card (22–25s):** Repository URL and one-line install command. Keep the command matching `v0.79.0`: `uv tool install https://github.com/cynkai/git-whatelse/releases/download/v0.79.0/git_whatelse-0.79.0-py3-none-any.whl`.

Capture checklist: no terminal history with private paths, no tokens, no browser tabs with personal data, consistent dark or light theme, readable captions, and a final file size suitable for GitHub/README embedding.

## 6. Anticipated objections and FAQ

**"Isn't this just sorting by file frequency?"**
No. Frequency ranking is included as a baseline in the benchmark. On the 420 trials, frequency recovered 105/420 hidden paths in the top three, while the default co-change rule recovered 119 and broader suggestions recovered 204. Frequency is still useful as a sanity check and is shown in replay diagnostics.

**"A file changed together with another file before. Why should it change now?"**
It should not automatically. A suggestion is a cue to look, with the observed counts and evidence commits attached. The benchmark measures recovery of recorded edits in the original commits, not whether a reviewer would find the suggestion useful. The reviewer decides whether the change belongs.

**"Does it send my code to a server?"**
The CLI reads local Git metadata and runs offline. The demo creates a temporary Git repository locally. The GitHub Action runs on the GitHub Actions runner; local review does not require an API key. Optional PR comments use the workflow token and permissions described in the README.

**"Does it need an LLM or API key?"**
No. The repository's CLI and Action use Git history and scoring rules, not a hosted model. `uv tool install` needs network access once to download the release wheel; subsequent local review uses Git metadata only.

**"What languages does it support?"**
It is language-agnostic because it works on changed paths and Git history rather than parsing source code. That also means it cannot understand semantics, generated code, or build rules beyond the path filters and history evidence.

**"Why are there so many 0.x releases?"**
The project is still pre-1.0 and has shipped frequent small releases; `v0.79.0` is the latest published release and is the version pinned in the README, examples, and release links. Expect APIs and defaults to keep evolving. Pin a tag or commit SHA if you need stability. Tests and release workflows cover the current version.

**"Will it block my commits or pull requests?"**
Suggestions are advisory. A normal review exits with status 0 whether it suggests files or finds none. The pre-commit hook prints suggestions and does not block commits; an invalid policy or Git error stops it. In GitHub Actions, `require-full-history: 'true'` can fail early on a shallow checkout if you opt in.

**"What about monorepos and large commits?"**
The default review scans up to 500 first-parent commits, requires at least 3 joint changes, 60% confidence, and 1.2× lift, and ignores commits touching more than 25 paths. You can change these in `.whatelse.json` or CLI/Action options, and use `--focus`, include, and exclude patterns to narrow the change. Very large histories may need more tuning; large-monorepo performance is **미검증**.

**"What if my clone is shallow or the repository is young?"**
You may get no suggestions. Replay and review explain when history is missing or thresholds are not met. `git fetch --unshallow` (or `fetch-depth: 0` in `actions/checkout`) helps for branch and Action reviews.

**"Does it work on Windows and macOS?"**
The test workflow matrix includes Ubuntu (Python 3.10), macOS (Python 3.13), and Windows (Python 3.14), including the composite Action and standalone build checks. The launch audit also ran the standalone `.pyz`, wheel install, and `uvx` paths on macOS with Python 3.13. Other environments are **미검증** unless CI covers them.

**"Is it ready for production?"**
It is an MIT-licensed pre-1.0 advisory tool with a standard-library test suite and release verification. Start on a trial branch or a single repository, keep `require-full-history` and policy changes explicit, and review the evidence before acting on a suggestion. No production SLA is claimed.

**"How can I contribute if I don't know the codebase?"**
Small synthetic Git histories that reproduce a surprising suggestion or miss are very useful. See [CONTRIBUTING.md](../../CONTRIBUTING.md) and open a feature request or bug report with a minimal example.

## 7. Metrics and measurement

### Baseline (verified 2026-12-23)

| Metric | Baseline | Source |
| --- | ---: | --- |
| GitHub stars | 0 | `gh repo view cynkai/git-whatelse` |
| Forks | 0 | GitHub repository metadata |
| Open issues | 0 | GitHub repository metadata |
| Subscribers | 0 | GitHub repository metadata |
| Release asset downloads (v0.79.0) | `.pyz` 4, wheel 5, `SHA256SUMS` 4 | GitHub Releases API, includes audit downloads |
| Test suite | 569 tests passing | local `python3 -m unittest discover -s tests` |

### Goals for the launch window

These are planning goals, not verified results. Adjust them with the maintainer before launch.

| Horizon | North-star / lagging goal | Leading indicators |
| --- | --- | --- |
| Week 1 | Publish Show HN + GeekNews without factual corrections; collect reproducible reports of hits and misses | Post comments, issue quality, README clicks if measurable |
| Week 2 | Compare developer channels by useful reports and changes in stars | Stars delta, unique commenters, release downloads delta |
| Week 3 | Product Hunt / LinkedIn / Reddit reach maintainers and workflow users | Upvotes (if PH), profile visits, stars, install attempts |
| Week 4 | 1,000 stars (launch aspiration from the project brief; not a guarantee) or a clear learning on what blocked it | Stars, forks, downloads, returning contributors, merged follow-up PRs |

### Measurement plan and limitations

- Snapshot `gh repo view cynkai/git-whatelse --json stargazerCount,forkCount,issues,subscribersCount` daily during the launch window.
- Snapshot release asset `downloadCount` for `v0.79.0` and later releases. Downloads include automated fetches and are not unique users.
- GitHub Pages has no analytics configured in this repository. Treat demo traffic as **미검증** unless analytics or privacy-respecting counters are added with approval. If campaign tracking is added, use clearly documented campaign parameters and disclose it.
- Track channel-side metrics (post points/upvotes, comments, referrers shown in channel dashboards) separately from repository metrics.
- Record only verified facts in public updates. Do not present target numbers as achieved results.

## 8. Pre-launch checklist

### Maintainer checks before announcing a release

1. Check [the security policy](../../SECURITY.md) and run `gh api repos/cynkai/git-whatelse/private-vulnerability-reporting --jq .enabled` with repository admin access. The result was `false` on 2026-12-23. With maintainer approval, enable private reporting in repository settings and verify both `true` and the reporter-facing button. Otherwise confirm who monitors public contact requests and which private channel they will provide. Preview the form without submitting it.
2. Compare `python3 -c 'from whatelse import __version__; print(__version__)'` with `gh release view --json tagName,assets --jq '.tagName, .assets[].name'`. Expect the matching tag, wheel, `git-whatelse.pyz` and `SHA256SUMS`. Verify both downloads against the checksums before trying the [quickstart](../../README.md). Hold announcements if assets are missing.
3. For an approved Pages refresh, manually run [Demo site](../../.github/workflows/demo-site.yml) on upstream `main` after the wheel is public. Push and PR runs only validate matching changes. Check the deploy job and the live pages separately. A newer main commit can hide the SHA pin option even when deployment succeeds.
4. From the checkout run `python3 git-whatelse demo`. Compare the first suggestion and 4/5 evidence with [Parser only](https://cynkai.github.io/git-whatelse/). Switch to **Parser and test** and confirm the test is already included. Select **90% confidence minimum** and confirm 80% falls below the cutoff. Open [Replay](https://cynkai.github.io/git-whatelse/replay.html), expand a trial and check the reproduction instructions before recording.

On 2026-12-23, the latest release had all three assets. The [last manual deployment](https://github.com/cynkai/git-whatelse/actions/runs/49448173474) succeeded on December 15. The live HTML referenced v0.79.0 and listed all three scenarios.

### Sign-off

- [x] README.md and README.ko.md have a one-line pitch, hero image, quickstart, and trust badges.
- [x] Install commands verified on 2026-12-23: `uv tool install` release wheel, `uvx` release wheel, standalone `.pyz` with `SHA256SUMS`, and wheel install in a clean venv.
- [x] CONTRIBUTING.md, CHANGELOG.md, SECURITY.md, CODE_OF_CONDUCT.md, issue forms, and PR template added.
- [x] docs/launch/LAUNCH_KIT.md added.
- [ ] Demo GIF recorded and reviewed (not yet present).
- [ ] Private vulnerability reporting enabled in repository settings, or the SECURITY.md process confirmed by the maintainer.
- [ ] Launch posts approved by the maintainer; external posting is intentionally left for approval.
- [ ] Product Hunt page and any community-specific rules checked before posting.
