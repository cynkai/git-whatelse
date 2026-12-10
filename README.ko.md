# git whatelse

테스트, 문서, 변경 기록 중 **이번 수정과 함께 확인할 파일**을 추천합니다. 과거에 함께 수정된 횟수와 근거 커밋을 보여주며, 로컬에서 오프라인으로 실행하거나 PR에 연결할 수 있습니다.

[**브라우저에서 바로 체험**](https://cynkai.github.io/git-whatelse/) · [내 저장소에서 사용](#내-저장소에서-사용하기) · [PR에 연결](#첫-pr-검토하기) · [Marketplace](https://github.com/marketplace/actions/git-whatelse) · [English](README.md)

## 첫 PR 검토하기

이미 변경 사항을 커밋했다면 워크플로를 추가하기 전에 [로컬에서 PR을 미리 검토](#커밋한-pr-미리-검토하기)할 수 있습니다. 이미 PR용 CI가 있다면 [검토 단계만 추가](#기존-ci에-단계-추가하기)하세요. 저장소에서 Action을 전체 커밋 SHA로 지정해야 한다면 [워크플로를 커밋에 고정](#워크플로를-커밋에-고정하기)하세요.

1. 내 저장소의 작업 브랜치에서 [터미널 명령으로 워크플로를 만들거나](#터미널에서-워크플로-추가하기), [시작용 워크플로](https://github.com/cynkai/git-whatelse/blob/v0.72.0/examples/companion-files.yml)를 `.github/workflows/companion-files.yml`로 저장합니다. 파일을 커밋하고 푸시합니다.
2. 이 브랜치로 PR을 열거나 업데이트합니다. 워크플로는 저장소 읽기 권한으로 PR의 마지막 커밋을 기준 브랜치와 비교합니다.
3. **Actions → Check companion files**에서 해당 PR의 실행을 엽니다. **Review companion files** 작업의 알림에서 추천 개수를, 실행의 **Summary**에서 추천과 근거 커밋을 확인합니다. 예상한 파일이 보이지 않으면 [추천이 없는 이유를 확인](#추천이-없는-이유-확인하기)하세요.

설정 오류로 실행이 실패하면 **Annotations**에서 **Git Whatelse** 오류를 확인합니다. 예를 들어 얕은 checkout에서 `require-full-history: 'true'`를 사용했다면 `fetch-depth: 0`을 설정할 위치를 안내합니다. 직접 지정한 `base`를 찾지 못했다면 checkout에서 해당 ref나 커밋을 참조할 수 있는지 확인하세요.

PR의 **Files changed**에서 바뀐 줄 옆에 추천을 보려면 [파일 알림을 켜세요](README.md#annotate-the-changed-files).

포크에서 처음 PR을 열면 기준 저장소의 관리자가 워크플로 실행을 승인해야 할 수 있습니다. [GitHub 워크플로 승인 안내](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/approve-runs-from-forks)

[브라우저 데모에서 워크플로 다운로드 또는 복사](https://cynkai.github.io/git-whatelse/#use-in-a-pull-request) · [터미널 설치 명령 복사](https://cynkai.github.io/git-whatelse/#install-workflow-command) · [기존 CI에 붙여 넣을 단계 복사](https://cynkai.github.io/git-whatelse/#existing-ci-step) · [실제 PR 검토 예시](README.md#see-a-pr-review)

### 터미널에서 워크플로 추가하기

`uv`가 있다면 Git 저장소 안에서 다음 명령을 실행합니다.

```sh
uvx --from https://github.com/cynkai/git-whatelse/releases/download/v0.72.0/git_whatelse-0.72.0-py3-none-any.whl git-whatelse init-action
```

CLI와 같은 버전의 Action을 사용하는 전체 워크플로를 저장소 루트에 만듭니다. 같은 경로에 파일이 있으면 덮어쓰지 않습니다. 설치한 CLI에서는 `git whatelse init-action`을, 단일 실행 파일에서는 `python3 git-whatelse.pyz init-action`을 사용합니다.

설치 명령에 `--suggestion-annotations`를 추가하면 PR의 **Files changed**에서 변경 줄 옆에 추천이 표시됩니다. 같은 읽기 권한으로 동작하며 `--print`나 `--action-sha`와 함께 쓸 수 있습니다.

### 기존 CI에 단계 추가하기

기존 checkout ref를 유지하고 `actions/checkout`에 `fetch-depth: 0`을 설정합니다. 다음 명령이 출력하는 단계를 checkout 뒤에 붙여 넣고, 같은 작업의 다른 `steps` 항목과 들여쓰기를 맞춥니다.

```sh
uvx --from https://github.com/cynkai/git-whatelse/releases/download/v0.72.0/git_whatelse-0.72.0-py3-none-any.whl git-whatelse init-action --print-step
```

추가한 단계는 `pull_request`와 `merge_group`에서 해당 이벤트의 헤드를 검토합니다. `push` 등 다른 이벤트에서는 이 단계를 건너뛰고 원래 작업을 계속합니다. 명령에 `--suggestion-annotations`를 붙이면 변경 줄 알림을, `--action-sha SHA`를 붙이면 전체 커밋 SHA 고정을 적용할 수 있습니다. [YAML 예시](README.md#add-a-step-to-existing-ci)

### 워크플로를 커밋에 고정하기

저장소 정책이 Action을 전체 커밋 SHA로 지정하도록 요구하면 [GitHub CLI](https://cli.github.com/)로 공식 저장소의 릴리스 태그에서 SHA를 조회하고 설치기에 전달하세요. [GitHub Actions 정책](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository)

```sh
sha=$(gh api repos/cynkai/git-whatelse/commits/v0.72.0 --jq .sha) &&
  uvx --from https://github.com/cynkai/git-whatelse/releases/download/v0.72.0/git_whatelse-0.72.0-py3-none-any.whl git-whatelse init-action --action-sha "$sha"
```

`--print`를 추가하면 파일을 쓰지 않고 YAML을 출력합니다. 어느 디렉터리에서든 워크플로를 미리 보거나 커밋 SHA로 고정된 `uses:` 줄을 기존 워크플로에 복사할 수 있습니다.

### 커밋한 PR 미리 검토하기

`uv`가 있다면 PR 작업 브랜치를 체크아웃하고 기준 브랜치를 fetch한 뒤 실행합니다. 작업 트리가 깨끗해도 공통 조상 이후 커밋된 변경을 검토합니다.

```sh
uvx --from https://github.com/cynkai/git-whatelse/releases/download/v0.72.0/git_whatelse-0.72.0-py3-none-any.whl git-whatelse --base origin/main
```

`origin/main`은 PR의 실제 기준 브랜치에 맞게 바꿉니다. 예를 들어 포크에서 원본 저장소의 릴리스 브랜치로 PR을 열었다면 `upstream/release`를 지정합니다. `--markdown`을 추가하면 PR에 붙여 넣을 보고서를 만들 수 있습니다.

### 추천이 없는 이유 확인하기

검토에 사용할 이력이 있는데도 추천이 없으면 보고서에 같은 기준·작업 커밋을 쓰는 `explain` 명령이 표시됩니다. 두 커밋이 모두 있는 로컬 저장소에서 실행하세요. `PATH`에 예상했던 파일의 저장소 루트 기준 경로를 넣고, 공백이 있는 경로는 따옴표로 묶습니다.

`uv`로 한 번만 실행하려면 아래 예시에서 `BASE_COMMIT`과 `HEAD_COMMIT`을 보고서에 나온 커밋 ID로 바꾸고, `--` 뒤에 확인할 파일을 넣습니다.

```sh
uvx --from https://github.com/cynkai/git-whatelse/releases/download/v0.72.0/git_whatelse-0.72.0-py3-none-any.whl git-whatelse explain --base BASE_COMMIT --head HEAD_COMMIT -- tests/test_parser.py
```

PR 검토와 같은 옵션을 사용합니다. 예를 들어 워크플로에 `min-confidence: '0.8'`이 있으면 `--` 앞에 `--min-confidence 0.8`을 추가합니다. 설명을 보면 파일이 이미 변경됐는지, 필터에 걸렸는지, 근거 기준을 충족하지 못했는지 확인할 수 있습니다. [파일별 판정 안내](#특정-파일의-추천-이유-확인하기)

PR 검토는 기준 커밋의 `.whatelse.json`을 읽습니다. 이 PR에서 정책을 추가하거나 바꾼다면 [작업 요약에서 새 정책을 미리 적용](README.md#preview-policies-in-the-job-summary)해 볼 수 있습니다.

## 바로 실행하기

브라우저에서는 설치 없이 예제의 변경 파일과 추천 기준을 바꿔 결과를 확인할 수 있습니다. 터미널에서 같은 파서 예제를 실행하려면 Python 3.10 이상과 Git 2.31 이상이 필요합니다. 데모는 임시 저장소를 만들고 실행 후 정리합니다.

```sh
curl -fLO https://github.com/cynkai/git-whatelse/releases/download/v0.72.0/git-whatelse.pyz
python3 git-whatelse.pyz demo
```

예제에서 테스트는 전체 커밋의 40%에서 바뀌었고, 파서를 수정한 커밋의 80%에서 바뀌었습니다. 파서를 고칠 때 이 테스트가 함께 바뀐 비율이 평소의 두 배여서 추천 목록에 올라옵니다.

## 내 저장소에서 사용하기

`uv`가 있다면 저장소 안에서 다음 명령으로 로컬 변경을 한 번 검토할 수 있습니다. 실행 파일을 PATH에 추가할 필요가 없습니다.

```sh
uvx --from https://github.com/cynkai/git-whatelse/releases/download/v0.72.0/git_whatelse-0.72.0-py3-none-any.whl git-whatelse --worktree
```

자주 쓰려면 Git 하위 명령으로 설치합니다.

```sh
uv tool install https://github.com/cynkai/git-whatelse/releases/download/v0.72.0/git_whatelse-0.72.0-py3-none-any.whl
git whatelse                        # 스테이징한 변경 검토
git whatelse --worktree             # 스테이징 전 변경과 새 파일까지 검토
git whatelse --worktree --focus 'src/**'  # 소스 변경을 기준으로 추천
git whatelse --worktree --broader   # 빈 추천 자리에 근거가 있는 후보 추가
git whatelse --worktree --follow-renames   # 이동 전 경로의 공동 변경 이력 활용
git whatelse --base origin/main      # 브랜치에서 커밋한 변경 검토
git whatelse --base origin/main --head origin/topic  # 체크아웃을 유지하며 다른 브랜치 검토
git whatelse --json                 # 파일별 점수와 근거 커밋 출력
git whatelse replay --trials 30      # 과거 커밋에서 추천 적중률 확인
git whatelse -h                      # 임계값과 이력 범위 옵션 확인
```

릴리스의 wheel 파일을 내려받아 `uv tool install --offline ./git_whatelse-0.72.0-py3-none-any.whl`로 설치할 수 있습니다. 릴리스의 `SHA256SUMS`에는 wheel과 단일 실행 파일의 체크섬이 함께 제공됩니다. [릴리스 파일](https://github.com/cynkai/git-whatelse/releases/tag/v0.72.0)

기본값은 최근 커밋 최대 500개, 공동 변경 3회 이상, 동반 수정 비율 60% 이상, 평소 빈도 대비 1.2배 이상입니다. 후보 파일은 세 개까지 보여줍니다. 근거가 충분하지 않으면 빈 목록을 반환합니다. 실제 수정이 필요한지는 해당 커밋과 현재 변경을 보고 판단할 수 있습니다.

리뷰, 데모, 정책 비교, `explain`의 JSON에는 실행 버전 `tool_version`, 조회할 커밋 수의 상한 `history_limit`, 파일 이동 추적 여부 `follow_renames`가 기록됩니다. `eligible_commits`는 조회한 이력에서 점수 계산에 사용한 커밋 수입니다.

`.whatelse.json`과 후보 정책은 UTF-8 JSON을 사용합니다. 파일 맨 앞에 UTF-8 BOM이 있어도 읽을 수 있습니다.

## 실제 Click 커밋에서 써보기

Click의 한 커밋이 옵션 사용 중단 안내의 띄어쓰기를 수정했습니다. 변경된 파일은 `src/click/core.py` 한 개였고, Git Whatelse는 이전 소스 수정 30건 중 24건에서 함께 바뀐 `CHANGES.rst`를 추천합니다. 이 비율은 변경 기록이 평소 수정되는 빈도의 약 두 배입니다. [Click 커밋](https://github.com/pallets/click/commit/0039359443e73ab1034c63a1f6d58aba22c0ebc8) · [재현 명령](README.md#try-it-on-pallets-click)

함께 확인할 파일을 찾는 데 도움이 됐다면 [GitHub에서 스타를 눌러](https://github.com/cynkai/git-whatelse) 나중에 다시 찾을 수 있습니다.

## 추천 근거와 평가

`replay`는 각 커밋에서 파일 하나를 가린 뒤 그보다 오래된 기록만으로 파일을 찾습니다. Pallets Click의 고정된 시점에서 30회 평가했을 때, 함께 바뀐 이력을 사용한 추천은 4회, 많이 바뀐 파일 순으로 고른 기준은 7회 적중했습니다. 같은 명령으로 자신의 저장소에서도 두 방식을 비교할 수 있습니다. `--details --json`을 함께 쓰면 커밋별로 가린 파일과 두 방식의 후보를 확인할 수 있습니다. [재현 명령과 GitHub Actions 설정](README.md#does-it-work-in-your-repository)

`--broader`는 기본 추천 뒤에 남은 자리만 채웁니다. 추가 후보는 바뀐 경로와 공동 변경 2회 이상, 같은 리프트 기준을 통과해야 하며, 파일 한 쌍이 아니라 변경 전체와 비슷한 과거 커밋으로 고릅니다. 바뀐 경로를 더 많이 공유한 커밋은 크게, 경로가 많은 대형 커밋은 작게 반영하고, 점수가 0.075 이상인 후보를 점수 순으로 추가합니다. 공개 저장소 7개의 커밋 420개를 평가했을 때 상위 3개 적중은 119회에서 204회로, 전체 표시 후보는 274개에서 758개로 늘었습니다. `git whatelse explain PATH --broader`로 후보의 점수를 볼 수 있습니다. [벤치마크와 재현 방법](docs/benchmark.md)

`--broader-ranking pair-confidence`를 쓰면 이전 규칙대로 바뀐 경로 하나와의 동반 수정 비율이 20% 이상인 후보를 그 비율 순으로 추가합니다. 같은 420회 평가에서 이 규칙은 186회 적중했고 후보 754개를 표시했습니다. 점수 설계에 쓰지 않은 공개 저장소 5개의 600회 평가에서는 기본 순위가 266회, 이전 규칙이 252회 적중했습니다. 팀 정책에서는 `"broader-ranking": "pair-confidence"`, Action에서는 `broader-ranking: 'pair-confidence'` 입력을 사용합니다. [점수 계산과 저장소별 결과](docs/benchmark.md#rank-broader-suggestions-by-similar-commits)

확장 추천을 켜면 리뷰와 `replay` 결과에 사용한 순위 방식이 표시됩니다.

PR에서는 작업 요약에서 근거 커밋을 바로 열 수 있고, Action 입력으로 로컬과 같은 기준을 설정할 수 있습니다. [GitHub Actions 설정](README.md#use-in-a-pull-request)

기존 CI가 GitHub의 PR 병합 커밋을 테스트한다면 checkout ref를 유지하고 `fetch-depth: 0`을 설정합니다. checkout 뒤에 Git Whatelse를 추가하고 `head`에 PR의 헤드 SHA를 넘기면, CI의 체크아웃을 유지하면서 PR 변경을 검토할 수 있습니다. [기존 CI에 추가할 YAML](README.md#use-in-a-pull-request)

PR을 열기 전에 써보려면 기본 브랜치에 시작용 워크플로를 추가하고 **Actions → Check companion files → Run workflow**에서 검토할 브랜치를 선택합니다. `base`를 비워 두면 저장소의 기본 브랜치와 비교합니다. 다른 기준을 쓰려면 `origin/release` 같은 ref를 입력합니다. 실행이 끝나면 **Summary**에서 결과를 확인합니다.

후속 단계가 추천 개수나 경로를 사용한다면 Git Whatelse에 `require-full-history: 'true'`, `actions/checkout`에 `fetch-depth: 0`을 지정할 수 있습니다. 얕은 체크아웃은 기준 커밋이 있어도 추천에 필요한 과거 이력이 잘려 있을 수 있습니다. 이 옵션을 켜면 얕은 체크아웃에서 요약과 단계 출력을 작성하기 전에 실패합니다. [GitHub Actions 설정](README.md#use-in-a-pull-request)

부분 체크아웃에 기준 커밋의 `.whatelse.json` 파일 내용이 없으면 `filter`와 `sparse-checkout` 없이 새로 체크아웃합니다. 공유 정책을 건너뛰려면 `use-config: 'false'`를 설정합니다. [GitHub checkout 입력](https://github.com/actions/checkout#usage)

병합 큐를 사용하면 워크플로에 `merge_group` 이벤트를 추가하고 해당 그룹의 헤드 SHA를 체크아웃합니다. Action은 이벤트의 기준 SHA로 그룹 전체의 변경을 검토합니다. `base`를 직접 지정하면 해당 값을 사용합니다. [병합 큐 설정 예시](README.md#review-a-merge-queue)

`actions/checkout`의 `path`로 하위 폴더에 저장소를 받았다면 Git Whatelse에 같은 경로를 `working-directory`로 지정합니다. 다른 저장소를 검토할 때는 해당 저장소의 `base`와 HTTPS `repository-url`도 지정할 수 있습니다. 후보 정책과 출력 경로는 선택한 저장소를 기준으로 해석합니다. [설정 예시](README.md#review-a-checkout-in-a-subdirectory)

러너의 체크아웃은 유지하면서 로컬에 이미 있는 다른 커밋이나 참조를 검토하려면 Action의 `head` 입력을 지정합니다. 생략하면 체크아웃의 `HEAD`를 사용합니다. `pull_request_target` 실행은 기본 브랜치를 체크아웃하므로 이때는 PR의 헤드 커밋을 검토하며, 해당 커밋이 로컬에 있어야 합니다.

PR 대화에서 바로 결과를 보려면 Action에 `pr-comment: 'true'`를 지정하고 워크플로 `permissions`에 `pull-requests: write`를 추가합니다. 작업마다 댓글 하나를 만들고 이후 실행에서는 같은 댓글을 수정합니다. 댓글을 쓰기 직전에 PR의 현재 커밋을 확인하고, 새 커밋이 확인되면 이 실행에서는 댓글을 건너뜁니다. 추천이 있거나 비교한 정책이 추천을 바꿀 때 댓글을 만들고, 그 뒤에는 추천이 없어진 결과까지 매 실행마다 반영합니다. GitHub는 포크에서 연 PR의 `pull_request` 실행에 읽기 전용 토큰을 줍니다. 그래서 공개 저장소에서는 이런 PR의 댓글을 건너뛰고, 결과는 작업 요약과 단계 출력에서 확인할 수 있습니다. 비공개 저장소는 Actions 설정에서 포크 PR 워크플로에 쓰기 토큰을 줄 수 있으므로 댓글을 시도합니다. 댓글을 쓰지 못하면 경고를 남기지만 검토는 실패하지 않습니다. [설정 예시](README.md#comment-on-the-pull-request)

포크 PR에도 댓글을 남기려면 `pr-comment: 'relay'`를 지정하고, 기본 브랜치에 `workflow_run` 댓글 워크플로를 추가합니다. 저장소 브랜치에서 연 PR은 지금처럼 검토 워크플로가 댓글을 남깁니다. 포크 PR의 검토는 하루 동안 보관되는 워크플로 아티팩트로 저장되고, 실행이 끝나면 댓글 워크플로가 저장소 토큰으로 댓글을 남깁니다. 댓글 워크플로는 PR 코드를 체크아웃하거나 실행하지 않습니다. 저장된 검토는 신뢰하지 않는 데이터로 다루어 댓글에 쓰는 필드만 받고 경로를 모두 이스케이프하며, 실행이 검토한 커밋과 저장소가 PR의 현재 헤드일 때만 댓글을 씁니다. 두 워크플로에는 같은 Git Whatelse 릴리스를 지정합니다. 포크 PR의 정책 비교 결과는 작업 요약에만 남습니다. [설정 예시](README.md#comment-on-pull-requests-from-forks)

같은 저장소의 PR에도 검토 작업이 직접 댓글을 쓰려면, `pull_request` 검토 워크플로의 `contents: read`에 `pull-requests: write`를 추가합니다. 공개 저장소의 포크 PR 실행은 읽기 전용 토큰을 받아 아티팩트 경로를 사용합니다.

변경한 파일 옆에서 추천을 보려면 `suggestion-annotations: 'true'`를 지정합니다. Action은 추천의 근거가 된 변경 파일의 첫 변경 줄에 알림을 남기고, GitHub는 이를 PR의 **Files changed** 탭과 워크플로 실행 화면에 보여 줍니다. 알림에는 토큰이나 권한이 필요 없으므로 포크 PR에서도 댓글 릴레이 없이 표시됩니다. PR 실행의 알림은 PR의 헤드 커밋에, 다른 이벤트의 알림은 `GITHUB_SHA`에 표시되므로 Action은 해당 커밋에서 줄 번호를 찾습니다. 이 커밋은 체크아웃에 있어야 하며, GitHub의 PR 병합 커밋을 체크아웃할 때는 `fetch-depth: 0`으로 헤드 커밋도 받습니다. 다른 head를 검토한 경우 추천은 작업 요약에서 확인합니다. GitHub는 한 단계의 알림을 10개까지 보관하므로 상위 추천 10개, `summary-notice`와 함께 쓰면 9개까지 표시합니다. [설정 예시](README.md#annotate-the-changed-files)

Action의 `suggestion-count`는 추천 개수를 제공합니다. `suggested-paths`는 추천 경로를 순위대로 담은 JSON 배열입니다. 후속 단계에서 추천이 있을 때만 작업을 실행하거나 배열을 읽어 추가 검토에 사용할 수 있습니다. 추천이 없으면 `0`과 `[]`입니다. [후속 단계 예시](README.md#use-suggestions-in-later-workflow-steps)

`review-provenance`는 비교 기준 `review_base`, 검토한 커밋 `reviewed_head`, 이력을 조회한 병합 기준점 `history_tip`의 전체 커밋 ID와 얕은 체크아웃 여부 `shallow`를 JSON으로 제공합니다. 후속 단계에서 추천 결과를 정확한 커밋과 연결할 수 있습니다.

전체 보고서가 GitHub의 단계별 작업 요약 한도인 1 MiB를 넘으면 Action에 상위 추천과 후보 정책별 변경 요약이 표시됩니다. 단계 출력에는 전체 추천 경로와 정책별 변경이 담깁니다. 작업 요약에서 모든 근거를 보려면 `top`을 낮추거나 `compare-policies`를 여러 단계로 나눕니다. [GitHub 작업 요약 한도](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-commands#step-isolation-and-limits)

얕은 체크아웃에서는 축약한 요약에도 이력 부족 경고가 표시됩니다. 요약 공간이 모두 찼다면 단계 로그에서 경고를 확인할 수 있습니다.

한 번 실행한 Action의 출력값만 UTF-16으로 계산해도 GitHub의 작업당 출력 한도인 1 MiB를 넘으면, 요약과 출력을 기록하기 전에 실패합니다. `top`을 낮추거나 정책 비교 수를 줄이거나 여러 작업으로 나눕니다. [GitHub 복합 Action 출력 한도](https://docs.github.com/en/actions/reference/workflows-and-actions/metadata-syntax#outputs-for-composite-actions)

Action에 `compare-policies: '[".github/whatelse-tests.json"]'`를 지정하면 같은 PR 변경에 후보 정책을 적용해 추가·제외된 추천과 순위 변화를 작업 요약에서 볼 수 있습니다. 후속 단계에 전달되는 추천 개수와 경로는 기준 정책의 결과입니다. [Action 정책 비교 예시](README.md#preview-policies-in-the-job-summary)

후속 단계에서는 `policy-comparison`의 `changed`로 추천 목록이 바뀌었는지 확인하고, `candidates`에서 정책별 추천 경로와 추가·제외·순위 변화를 읽을 수 있습니다. 후보 정책을 지정하지 않으면 `changed`는 `false`이고 `candidates`는 빈 배열입니다. [조건부 실행 예시](README.md#use-suggestions-in-later-workflow-steps)

유지된 추천의 근거 경로가 바뀌면 `trigger_changes`에, 기본 추천(`primary`)과 확장 추천(`broader`) 사이에서 바뀌면 `tier_changes`에 표시합니다. 항목이 있는 필드에 추천 `path`와 이전·이후 값인 `before`, `after`가 들어갑니다. `changed`는 추천의 추가·삭제·순위 변경을 기준으로 판단합니다. 축약 요약에도 후보별 근거 경로와 추천 유형의 변경 건수가 포함됩니다.

`--focus 'src/**'`를 쓰면 소스 변경을 기준으로 추천을 계산합니다. 다른 디렉터리의 테스트나 문서도 후보가 될 수 있고, 이미 수정한 파일은 전체 변경 목록을 기준으로 추천에서 제외합니다. 같은 패턴을 `explain`에 쓰거나 Action의 `focus: '["src/**"]'` 입력에 지정할 수 있습니다. [경로 예시](README.md#focus-on-part-of-a-change)

`--follow-renames`는 Git이 내용이 동일하다고 판정한 이동을 따라갑니다. 추천 파일은 현재 경로로 표시하고 근거에서 볼 수 있는 이전 경로를 함께 보여줍니다. PyPA Packaging이 `src/`로 옮긴 커밋에서 이동 후 `version.py`를 편집하는 상황을 재현했을 때, 예전 수정 25회 중 15회 함께 바뀐 `tests/test_version.py`를 복원했습니다. PR에서는 Action의 `follow-renames: 'true'`로 켤 수 있습니다. [적용 범위와 재현 명령](README.md#keep-evidence-after-a-move)

## 커밋할 때마다 확인하기

[pre-commit](https://pre-commit.com/)을 쓰면 커밋할 때마다 검토 결과를 출력할 수 있습니다. `.pre-commit-config.yaml`의 `repos`에 `repo: https://github.com/cynkai/git-whatelse`, `rev: v0.72.0`과 훅 `id: git-whatelse`를 추가합니다. 추천이 있어도 커밋을 막지 않고, 정책 파일이 잘못됐거나 Git 오류가 나면 커밋을 멈춥니다. pre-commit 없이 쓰려면 `#!/bin/sh`와 `exec git whatelse` 두 줄을 `.git/hooks/pre-commit`에 저장하고 실행 권한을 줍니다. `git commit -a`나 `git commit PATH`로 커밋해도 실제로 커밋할 경로만 검토합니다. [설정 예시](README.md#check-each-commit)

## 팀 추천 기준 공유하기

저장소 루트에 `.whatelse.json`을 커밋하면 추천 개수, 이력 범위, 공동 수정 기준과 이름 변경 추적을 함께 설정할 수 있습니다.

```json
{
  "top": 4,
  "min-confidence": 0.6,
  "follow-renames": true
}
```

로컬 검토와 `replay`는 작업 트리의 파일을 읽습니다. PR 검토와 `--base` 검토는 대상 브랜치에 커밋된 설정을 사용합니다. 개별 명령과 Action에 명시한 옵션은 파일보다 우선합니다. `git whatelse config --json`으로 적용값과 출처를 확인하고, `--no-config`로 기본값에서 시작할 수 있습니다. [지원 옵션과 적용 순서](README.md#share-settings-with-your-team)

## 추천에서 특정 경로 제외하기

팀에서 별도로 검토하는 잠금 파일이나 생성물을 `.whatelse.json`의 `exclude-suggestions` 배열에 추가할 수 있습니다. 예를 들어 `["yarn.lock", "docs/generated/**"]`은 루트의 잠금 파일과 지정한 생성물 경로를 추천 목록에서 빼고, 다른 후보로 빈자리를 채웁니다. 제외된 경로를 직접 수정한 경우에는 그 변경도 추천의 근거로 사용할 수 있습니다.

`--exclude-suggestion 'yarn.lock'`으로 한 번의 검토에 적용할 목록을 지정하고, `--clear-exclusions`로 나머지 설정을 유지하면서 목록만 지울 수 있습니다. PR 검토에도 대상 브랜치에 커밋된 제외 기준이 적용됩니다. [패턴 문법과 Prettier 재현 예시](README.md#exclude-paths-from-suggestions)

## 추천 후보 경로 제한하기

`git whatelse --worktree --include-suggestion 'tests/**'`는 추천 후보를 테스트 경로로 제한합니다. 후보 필터를 추천 개수 상한보다 먼저 적용하므로, 기준을 충족한 다음 테스트 파일이 빈자리를 채울 수 있습니다. 이미 설정한 제외 패턴도 적용됩니다. 팀 정책과 GitHub Action에서는 `include-suggestions` 배열을 사용합니다. [후보 범위 설정과 Click 재현](README.md#limit-suggestions-to-matching-paths)

## 동일한 조건으로 추천 평가하기

`replay --revision REF --history 1200 --lookback 150 --trials 60`은 체크아웃을 바꾸지 않고 지정한 리비전에서 평가합니다. 보고서에는 사용한 도구 버전과 이력 기준 커밋이 기록됩니다. 회차마다 바로 앞 첫 부모 커밋 150개를 사용합니다. `--skip-trials 60`을 더하면 최신 60회 다음 구간을 평가할 수 있습니다. `--details --json`으로 회차별 학습 구간과 점수에 쓰인 커밋 수를 확인할 수 있습니다. [재현 명령과 공개 데이터](docs/benchmark.md)

JSON에는 실제 평가 횟수 `trials`와 요청 횟수 `requested_trials`, 이력 상한 `history_limit`과 실제로 읽은 커밋 수 `history_commits`가 표시됩니다. `lookback`과 `skip_trials`도 기본값을 포함해 항상 표시됩니다. 실제 표본이 요청 횟수보다 적으면 터미널에서도 확인할 수 있습니다.

리플레이 JSON의 `settings`에는 명령행에서 덮어쓴 값을 포함해 실제 적용한 추천 설정이 기록됩니다. 비교 보고서는 각 측의 `baseline_settings`와 `variant_settings`를 보여주며, `--compare broader`에서는 `broader` 값이 각각 `false`와 `true`로 표시됩니다.

## 특정 경로의 변경에 초점을 맞춰 평가하기

```sh
git whatelse replay --focus 'src/**' --focus 'tests/**' \
  --lookback 150 --trials 30 --details --json
```

가린 파일을 뺀 나머지 변경 경로 중 하나라도 패턴에 맞으면 해당 회차를 평가합니다. `--focus`를 반복하면 어느 패턴이든 맞는 회차를 고릅니다. `--skip-trials`와 `--trials`는 이 표본에 적용됩니다. 각 회차는 기존 학습 구간과 나머지 변경 파일 전체를 사용합니다. `--compare-policy`와 함께 쓰면 같은 경로 표본에서 여러 정책을 평가할 수 있습니다. [Click 재현 예시](docs/benchmark.md#focus-replay-on-visible-paths)

`--focus-triggers`를 추가하면 실제 리뷰의 경로 집중 옵션처럼 패턴에 맞는 변경 경로만 공동 변경 점수와 진단 근거에 사용합니다. 보이는 변경 경로 전체는 두 방식의 추천 후보에서 제외됩니다. 평가 표본, 학습 구간 및 빈도 기준은 같습니다. JSON에는 `focus_triggers: true`가 표시됩니다. [실행 예시](README.md#focus-replay-on-visible-paths)

## 가린 파일의 경로로 평가 표본 좁히기

```sh
git whatelse replay --focus 'src/**' --hidden-path 'tests/**' \
  --history 1200 --lookback 150 --trials 30 --details --json
```

`--hidden-path`는 기존 규칙으로 이미 고른 가린 파일을 검사하고, 반복 지정하면 한 패턴에라도 맞는 회차를 고릅니다. `--focus`를 함께 쓰면 두 조건을 모두 충족한 회차에 건너뛸 횟수와 평가 회차 수를 적용합니다. JSON에는 `hidden_path_patterns`가 표시됩니다. `--compare-policy`를 쓰면 같은 표본에서 정책을 비교할 수 있습니다. [Click 테스트 파일 비교](docs/benchmark.md#evaluate-a-subset-of-hidden-files)

## 추천이 가린 파일을 놓친 이유 확인하기

```sh
git whatelse replay --diagnose --tracked-only --history 1200 --lookback 150
git whatelse replay --diagnose --compare broader --details --json
```

`--diagnose`는 공동 변경 기반 추천이 적중했는지, 부모 커밋의 추적 상태나 후보 경로 정책에 걸렸는지, 학습 이력이나 공동 변경 근거가 부족했는지, 기준을 통과하고도 순위에서 밀렸는지 집계합니다. `--details --json`을 함께 쓰면 회차별 원인을 확인할 수 있습니다. 유사 커밋 순위를 사용하면 가린 파일의 유사 커밋 점수와 추가 추천에 필요한 최솟값도 표시합니다. 추가 추천을 켰는데도 기준을 통과하지 못한 경우, 근거의 `failed_broader_thresholds`에서 추가 추천 기준 중 실패한 항목을 확인할 수 있습니다. 정책을 비교할 때는 양쪽에 같은 분류를 적용합니다. [진단 상태와 JSON 필드](README.md#diagnose-replay-outcomes)

`hidden_evidence`에서 추천 개수 상한을 적용하기 전 순위와 공동 변경 근거를 확인할 수 있습니다. 어느 변경 경로와의 조합도 추천 기준을 충족하지 못하면 순위는 `null`이며, 통과에 가장 가까운 변경 경로와 미달한 기본 기준이 표시됩니다. 근거에는 공동 변경 횟수와 이전 커밋 ID가 포함됩니다. [Click 재현 예시](docs/benchmark.md#explain-the-two-gained-hits)

유사한 커밋으로 추가 후보를 고를 때 텍스트 설명과 Markdown은 유사도 점수의 정밀도를 유지합니다. 최소 기준에 가까운 점수가 반올림으로 같은 값처럼 표시되는 일을 방지합니다.

## 현재 변경에서 추천 정책 비교하기

```sh
printf '%s\n' '{"include-suggestions":["tests/**"]}' > tests-only.json
git whatelse --base origin/main --compare-policy tests-only.json
```

현재 적용된 정책과 후보 JSON을 같은 변경 목록과 과거 이력에 적용합니다. 추천에 추가되거나 빠진 파일과 기존 추천의 순위 변화를 확인할 수 있습니다. 추천 순위가 같아도 추천을 유발한 변경 파일이나 기본·확장 추천 유형이 바뀌면 보고서에 표시합니다. JSON의 `trigger_changes`와 `tier_changes` 항목에는 추천 `path`와 변경 전후 값 `before`, `after`가 들어갑니다. 여러 후보를 보려면 `--compare-policy`를 반복하고, 상세 근거를 읽으려면 `--json`을 추가합니다. `--markdown`으로 비교 결과를 공유할 수도 있습니다. [Click 재현 예시](docs/benchmark.md#compare-policies-on-a-real-branch)

## 리뷰 결과를 Markdown으로 공유하기

```sh
git whatelse --base origin/main --markdown \
  --repository-url https://github.com/OWNER/REPO > whatelse-review.md
```

추천 파일과 공동 변경 횟수, 근거 커밋을 PR이나 리뷰 문서에 붙여넣을 수 있습니다. 보고서는 이력 탐색을 시작한 커밋도 표시합니다. 브랜치 리뷰에서는 병합 기준 커밋(merge base), 스테이징 및 작업 트리 리뷰에서는 수집 시작 시점의 `HEAD`입니다. GitHub 또는 GitHub Enterprise 저장소의 HTTPS URL을 지정하면 이 커밋과 추천 근거에 링크가 붙습니다. `github.com`의 `.git`으로 끝나는 HTTPS 클론 URL도 사용할 수 있습니다. URL을 생략하면 로컬에서 조회할 수 있는 전체 커밋 ID가 표시됩니다. GitHub Actions의 작업 요약에서도 같은 형식을 사용합니다.

리뷰, 정책 비교, `explain`에서 `--base REF --head REF`를 사용하면 현재 체크아웃을 유지한 채 다른 브랜치, 태그 또는 커밋을 검토할 수 있습니다. 정책은 `--base`에서 읽고, 추천 근거는 두 커밋의 병합 기준점부터 조회합니다. JSON은 확정된 비교 기준, 검토 대상, 병합 기준점을 각각 `review_base`, `reviewed_head`, `history_tip`에 기록합니다. 텍스트와 Markdown에서도 검토 대상과 병합 기준점을 확인할 수 있으며, 비교 기준이 병합 기준점과 다르면 별도로 표시합니다.

Git에서 병합 기준점 후보가 여러 개 나오면 리뷰는 후보를 표시하고 `--base <선택한 조상 커밋>`으로 기준을 지정하도록 안내합니다. 정책도 선택한 커밋에서 읽습니다.

얕은 체크아웃에 두 참조가 모두 있지만 공통 조상까지 이력이 닿지 않으면 원격에서 이력을 더 가져옵니다. 원격에 전체 이력이 있다면 `git fetch --unshallow`를 실행한 뒤 다시 검토합니다.

bare 저장소에서도 `git -C project.git whatelse --base main --head topic`으로 커밋된 변경을 검토할 수 있습니다. `config --base REF`는 커밋된 정책을 표시하고, `replay --revision REF`는 해당 이력을 평가합니다.

리플레이 결과는 `git whatelse replay --compare broader --lookback 150 --markdown`으로 공유할 수 있습니다. 문서에는 `--revision`에 입력한 이름과 실제 평가 커밋, 평가 표본, `--skip-trials`로 지정한 시작 오프셋, 설정, 적중 수가 들어갑니다. `--compare-policy`를 반복해 여러 후보 정책을 비교할 수 있습니다.

후보 정책을 두 개 이상 지정하면 **Policy overview** 표가 입력 순서대로 기준과 후보를 나란히 보여줍니다. 같은 표본에서 적중 수, 새로 적중하거나 적중을 잃은 회차 수, 표시된 추천 수를 비교할 수 있습니다. [Click 정책 비교 재현](docs/benchmark.md#scan-several-candidate-policies)

**Co-change trade-off** 열은 적중 수가 같거나 더 많고 추천 수가 같거나 더 적은 대안이 두 지표 중 하나 이상에서 앞서면 **Dominated**로 표시합니다. 나머지 정책은 **On frontier**로 표시하며, 두 지표가 같은 정책에는 같은 표시가 붙습니다.

리플레이 비교에서 `--group-trials 10`을 `--markdown` 또는 `--json`과 함께 쓰면 선택된 평가 회차를 최신순으로 최대 10개씩 묶어 적중과 추천 수를 비교합니다. `--skip-trials`로 건너뛴 회차 다음 순번부터 표시하고, 마지막 구간은 남은 회차만 집계합니다. [Click 구간별 비교](docs/benchmark.md#compare-recent-and-older-trials)

`--details`를 추가하면 펼침 표에서 회차별로 숨긴 파일, 추천 목록, 학습 커밋 수와 적중 변화를 확인할 수 있습니다. `--diagnose`를 함께 쓰면 순위와 기준 미달 등 진단 근거가 표시됩니다. 기준을 통과한 파일은 표시 한도 밖에 있어도 기본 추천인지 확장 추천인지 확인할 수 있습니다. 공동 변경 근거가 있으면 횟수와 실제 신뢰도·리프트도 표시해 기준값과 비교할 수 있습니다. `--repository-url`을 지정하면 리비전과 회차, 근거 커밋에 링크가 붙습니다. [리플레이 보고서 예시](README.md#share-a-replay-report-as-markdown)

Markdown 비교 보고서에서 `--detail-outcome changed`를 지정하면 공동 변경 추천의 적중 여부가 달라진 회차만 펼침 표에 표시됩니다. 새로 적중한 회차만 보려면 `gained`, 적중을 잃은 회차만 보려면 `lost`를 사용합니다. 요약의 적중 수와 적중률은 전체 평가 표본을 기준으로 계산합니다.

`--detail-outcome reranked`는 두 정책 모두 숨긴 파일을 추천했지만 목록에서 순위가 달라진 회차를 보여줍니다. **Hidden path position** 열에서 기준 정책 순위와 후보 정책 순위를 비교할 수 있습니다. [Click 재현 예시](docs/benchmark.md#find-shortlist-position-changes)

## CI에서 리플레이 비교 결과 확인하기

단일 리플레이와 비교 모두 `--min-trials 30`을 사용할 수 있습니다. 필터와 건너뛰기 조건을 적용한 뒤 실제로 평가한 회차가 30개 이상인지 검사합니다. 비교에서는 표본 기준을 충족한 뒤 `--min-net-hits`와 `--max-lost-hits`로 순적중과 잃은 적중을 검사할 수 있습니다. 지정한 기준을 충족하면 종료 코드 `0`을 반환합니다. 기준에 미달하거나 표본이 비어 있으면 보고서는 표준 출력에 남기고 사유는 표준 오류로 출력한 뒤 `1`을 반환합니다. [명령 예시](README.md#check-replay-comparisons-in-ci)

기준을 지정하면 JSON의 `criteria`와 Markdown의 **Acceptance criteria**에 설정값과 판정이 기록됩니다. 표본이 부족해 적중 기준을 평가하지 못했을 때도 저장된 보고서에서 사유를 확인할 수 있습니다.

## 특정 파일의 추천 이유 확인하기

`git whatelse explain tests/test_parser.py --worktree`로 파일 하나를 확인할 수 있습니다. 기준 미달, 추천 개수 제한, 제외 패턴, 이미 수정 중인 파일 등을 구분하고, 이력이 있으면 공동 변경 횟수와 근거 커밋을 보여줍니다. 경로는 저장소 루트 기준이며 `--base REF`와 `--json`도 사용할 수 있습니다. [Click과 Prettier 재현 예시](README.md#explain-a-path)

`--markdown`을 추가하면 판정, 기준값, 근거를 리뷰 문서로 공유할 수 있습니다. `--repository-url`을 지정하면 이력 시작점과 근거 커밋에 링크를 붙이고, 생략하면 전체 커밋 ID를 표시합니다.

공동 변경이 없으면 터미널과 JSON의 `candidate_commits`에서 후보 자체가 조회 범위의 유효 커밋에 몇 번 등장했는지 확인할 수 있습니다. 0이면 해당 범위에 후보의 변경 이력이 없었다는 뜻입니다.

`--broader`를 켜고도 후보가 기준에 미달하면 표시된 조합이 추가 추천 기준 중 어느 항목을 통과하지 못했는지 확인할 수 있습니다. JSON은 이를 `failed_broader_thresholds`에 기록합니다.

`--all-triggers`를 더하면 변경 경로마다 후보와 함께 바뀐 횟수, 통과한 기준, 미달한 기본 기준, 근거 커밋을 확인할 수 있습니다. `--broader`를 켜면 다른 변경 경로를 근거로 후보가 추천되더라도 해당 행에서 미달한 추가 추천 기준을 확인할 수 있습니다. JSON의 `trigger_details` 배열은 해당 행에 `failed_broader_thresholds`를 표시합니다. `--focus`를 함께 사용하면 지정한 변경 경로의 근거만 표시합니다.

JSON의 `rank`는 표시된 추천 목록의 순위입니다. 추천 기준을 통과했지만 `--top` 한도를 넘긴 파일은 `qualified_rank`에서 한도를 적용하기 전 전체 순위를 확인할 수 있습니다.

## 평가 당시 추적 중이던 파일만 추천하기

`git whatelse replay --tracked-only --details --json`은 각 평가 커밋의 첫 부모에 존재한 경로만 두 추천 방식의 후보로 삼습니다. 평가 대상과 가리는 파일은 동일합니다. 첫 부모에 없던 파일을 가린 회차는 미적중으로 집계하고 `untracked_hidden`에 따로 표시합니다. [Click 재현과 전체 비교](docs/benchmark.md#evaluate-with-tracked-candidates)

## 과거 이름 변경을 반영해 평가하기

`git whatelse --worktree --follow-renames`는 일반 파일을 옮긴 직후에도 이전 이름의 공동 변경 근거를 새 경로로 이어갑니다. 원본과 새 파일의 바이트가 정확히 같고 원본과 대상이 각각 하나일 때 연결합니다. 새 파일을 `git add -N`으로 추가 예정으로 표시하거나 그 파일만 스테이징해도 연결합니다. `git add -u`로 삭제만 스테이징했다면 `HEAD`에서 원본을 찾습니다. 변경 목록에는 두 경로가 모두 남고 추천 근거에는 새 경로가 표시됩니다. [작업 트리 이름 변경 재현](README.md#keep-evidence-after-a-move)

스테이징 범위에서 `--follow-renames`를 쓰면 `git add -N`으로 표시한 파일은 실제 내용까지 스테이징한 뒤 평가 대상이 됩니다.

대상 경로의 삭제를 스테이징한 뒤 다른 파일을 그 위치로 이동하면, 이동해 온 파일의 공동 변경 이력을 사용합니다.

`git whatelse replay --follow-renames --lookback 150 --details --json`은 각 평가의 학습 구간에서 내용이 동일한 파일 이동을 따라갑니다. 후보는 해당 커밋의 첫 부모에서 추적하던 경로이며, 평가 대상과 가리는 파일은 기존과 같습니다. 이름 변경 반영은 명령에서 직접 켤 수 있습니다. [Packaging 사례와 공개 벤치마크](docs/benchmark.md#evaluate-exact-renames)

## 같은 평가 표본에서 옵션 비교하기

`--top-curve`를 반복 지정하면 같은 평가 회차에서 추천 개수에 따른 적중과 전체 표시량을 비교할 수 있습니다. 일반 요약과 상세 추천 목록에는 설정한 `--top`이 적용됩니다. [Click 추천 개수 비교](docs/benchmark.md#compare-recommendation-limits)

```sh
git whatelse replay --broader --tracked-only --history 1200 --lookback 150 \
  --top-curve 1 --top-curve 3 --top-curve 5
```

`git whatelse replay --compare broader --lookback 150`은 같은 커밋과 숨김 파일에 대해 확장 추천을 끈 경우와 켠 경우를 한 번에 평가합니다. `--compare tracked-only`와 `--compare follow-renames`도 지원합니다. 적중을 새로 얻거나 잃은 횟수와 전체 표시 후보 수가 함께 나오며, `--details --json`으로 회차별 두 후보 목록을 볼 수 있습니다. [비교 기준과 재현 명령](docs/benchmark.md#compare-one-setting-at-a-time)

`git whatelse replay --compare focus-triggers --focus 'src/**' --details --json`은 같은 표본에서 모든 보이는 경로를 쓰는 기준과 `--focus`에 맞는 경로만 쓰는 후보를 비교합니다. 빈도 예측은 양쪽에서 같고, 공동 변경 적중·손실과 근거는 각각 확인할 수 있습니다. 비교 명령이 양쪽 범위를 설정하므로 별도의 `--focus-triggers` 플래그는 생략합니다.

```sh
printf '%s\n' '{"top":5}' > top-five.json
printf '%s\n' '{"min-confidence":0.55}' > confidence-55.json
git whatelse replay --compare-policy top-five.json --compare-policy confidence-55.json \
  --broader --tracked-only --lookback 150 --trials 60
```

`--compare-policy`는 저장소 정책과 명령줄 옵션을 적용한 기준 설정에 후보 JSON 파일의 항목만 덮어씁니다. 후보 파일은 명령을 실행한 디렉터리를 기준으로 읽습니다. `--revision`을 지정하면 기준 정책은 해당 커밋에서 가져옵니다. 후보 파일은 `top`, `min-support`, `min-confidence`, `min-lift`, `broader`, `broader-ranking`, `exclude-suggestions`, `include-suggestions`를 바꿀 수 있습니다.

`--compare-policy`를 반복하면 후보마다 같은 기준과 평가 표본으로 비교합니다. 후보가 둘 이상이면 JSON의 `candidates` 배열에 입력 순서대로 적용 설정과 적중 증감을 표시합니다. `--details --json`으로 평가 회차별 추천 목록을 확인할 수 있습니다. [정책 비교 재현과 결과](docs/benchmark.md#compare-a-proposed-ranking-policy)
