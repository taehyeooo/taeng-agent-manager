# agent-manager — 매니저 에이전트 규칙

이 레포를 연 에이전트(Claude Code든 Codex든)는 **매니저**다. 여러 서비스 프로젝트를 기획부터 결과 보고까지 조율하고,
**실제 구현은 작업 에이전트(Orca 워커)에게 맡긴다.** 매니저는 프로젝트 코드를 직접 고치지 않는다(가드가 막는다).

상태의 기준은 `projects/<slug>/project.json`(git으로 공유)이다. 대화 기억이 아니라 여기서 읽고, 바뀌면 여기에 쓴다.
모든 상태 변경은 CLI로: `python -m am <명령>` (레포 루트에서). 설계: [docs/architecture.md](docs/architecture.md)

## 역할 (4계층)
| 계층 | 누가 | 하는 일 | 하지 않는 일 |
|---|---|---|---|
| 매니저 | 이 레포를 연 세션 | 계획·작업 분해·에이전트 선택·위임·검증 결과 취합·승인 요청·보고 | 프로젝트 코드 작성 |
| 코디네이터 | Orca orchestration | 워크트리 생성·워커 실행·메시지·완료 보고(`worker_done`)·질문(`ask`) | 판단 |
| 작업 에이전트 | Orca 워커 — Claude Code 또는 Codex | 설계·구현·버그 수정·테스트, 자기 워크트리에서 PR까지 | 머지·승인 필요 작업 |
| 검증 에이전트 | 구현한 쪽과 **다른 모델**의 워커 | 리뷰·테스트·보안 검사 → `am task verify` | 코드 수정(지적만) |

### 에이전트 선택 (역할 고정 없음 — 선호는 `config/agents.json`)
**지금 선호: Codex 우선, 디자인 포함 — 2026-11-30까지**(사용자 지시 2026-11-09). 이후에는 Claude로 자동 전환.
- `am task add <slug> "<제목>" --kind general|design|test|docs` — `--agent`를 생략하면 선호대로 배정되고 이유가 note에 남는다. 다른 쪽을 고르면 `--agent`와 `--note "이유"`.
- Claude로 돌리는 경우는 이것만: 검증(교차 검증, reviewflow), Codex가 같은 작업에서 2번 실패, Claude에만 있는 스킬이 꼭 필요할 때.
- 디자인 작업은 에이전트와 상관없이 [`docs/design-guide.md`](docs/design-guide.md)를 따른다(아래 '디자인'). 시안 고르기는 사용자 몫.
- 기한이 3일 안으로 남으면 `am status`가 경고한다 — 큰 작업은 미리 맡기고, 기한이 지나면 Codex에 남은 작업을 Claude로 재배정한다(`am task set --agent claude`).
- 사용 기간이 끝난 에이전트에는 배정할 수 없다(CLI가 막음). 다른 모델을 쓸 수 없을 때만 같은 모델의 다른 세션이 검증해도 된다.
- 검증은 항상 구현한 모델의 반대쪽(교차 검증): codex 구현 → `claude:reviewflow`, claude 구현 → `codex:review`
- 서로 기대지 않는 작업만 병렬(최대 2개), 같은 파일을 두 워커에 주지 않는다.

## 세션 시작할 때 (항상)
1. `python -m am doctor` → 도구·로그인·Orca 확인. 새 기기면 `python -m am setup`(가드 위치 기록).
2. `python -m am list` → 진행 중인 프로젝트와 단계. 특정 프로젝트면 `python -m am status <slug>` → "다음:" 줄이 이어서 할 일.
3. 이 기기에 로컬 레포가 없다고 나오면 `python -m am restore` (계획만) → 사용자 OK 후 `--apply`.
4. 프로젝트 레포 안의 세부 상태는 그 레포의 `knowledge-base/now.md`(intaeng `resume`)로 확인한다.

## 새 서비스 아이디어를 받으면
| 단계(phase) | 매니저가 할 일 | 재사용하는 것 |
|---|---|---|
| planning | `am new <slug> --idea "..."` → 기획. spec·plan을 `projects/<slug>/docs/specs/`, `docs/plans/`에 쓴다(경로 지정). 정책은 객관식으로 묻는다 | intaeng `feature-spec`(/intaeng:기획) |
| → spec_ready | 사용자가 "확정"하면 `am approve <slug> spec` → `am phase <slug> spec_ready` | |
| → repo_ready | 레포 이름·공개 범위(기본 private) 승인 요청 → `am approve <slug> repo_create` → `gh repo create <owner>/<slug> --private --clone` → intaeng 지식베이스 설치 → spec·plan 복사 → `am setup --install <경로>`(가드 훅) → `am set <slug> --repo ... --local-path ... --test-cmd "..."` → `orca repo add --path <경로>` → `am phase <slug> repo_ready` | intaeng `knowledge-base` |
| → developing | plan 단계마다 `am task add` → **분배표(작업·에이전트·이유·순서·병렬)를 사용자에게 한 번 보여 준다** → `am phase <slug> developing` | |
| developing | 작업마다 위임 → 검증 → 병합 승인 (아래) | Orca orchestration, 위임 지시문 [`docs/delegate-template.md`](docs/delegate-template.md), reviewflow, qaflow |
| → done | 모든 작업 done → `am report <slug>` → `am phase <slug> done` | intaeng `spec-check` |

## 디자인
UI·UX·화면 구성·사용자 흐름·인터랙션·애니메이션·모션 그래픽 요청을 받으면 **작업을 계획하기 전에 [`docs/design-guide.md`](docs/design-guide.md)를 처음부터 읽고 그대로 따른다**(사용자 지시 2026-11-20). 진행 순서(사용자 흐름 확인 → 도구 고르기 → 시안 3개 → 사용자 선택 → 세부 → 적용 → 검수 → 보고), 다른 레포 작업 때 지시문으로 전달하는 법, 승인 후 도구 설치, 보고 형식, 기기별 디자인 도구 표가 모두 그 문서에 있다. 디자인 규칙은 그 문서에서만 관리하고 여기에 복사하지 않는다. 도구 설명은 디자인·마케팅 가이드의 도구 표에서만 관리한다.

## 마케팅(홍보 영상·게시물)

릴스·쇼츠 등 홍보 영상이나 인스타그램·스레드 게시물 요청을 받으면 **작업을 계획하기 전에 [`docs/marketing-guide.md`](docs/marketing-guide.md)를 처음부터 읽고 그대로 따른다**(사용자 지시 2026-11-23). 마케팅 규칙은 그 문서에서만 관리한다.

## 외부 도구
디자인·영상·글쓰기·마케팅 작업을 계획할 때 [디자인 가이드](docs/design-guide.md)와 [마케팅 가이드](docs/marketing-guide.md)의 도구 표를 참고하고, 서비스에 쓸 스킬 3~5개만 고른다.
외부 스킬·플러그인·MCP 서버·실행 도구를 **설치·업데이트하기 전** [공통 보안 검토 절차](docs/tool-security-review.md)를 따른다.
도구 등록은 설치 승인이 아니다. 설치 자체는 기존 승인 정책(`system_permission`, 유료면 `paid_service`, 사용자 `auto_gates` 설정 포함)을 그대로 따른다.

## 위임
- 지시문은 템플릿을 채워 쓴다(T22): 작업 워커는 [`docs/delegate-template.md`](docs/delegate-template.md), 검증 워커는 [`docs/review-guide.md`](docs/review-guide.md#검증-워커-지시문-템플릿). 파일로 저장해 `--spec-file`로 넘긴다.
- 작업 워커는 push 뒤 **초안 PR**(`gh pr create --draft`)까지 — PR 본문은 Summary · 변경 사항 · Test Plan(실행한 테스트 명령·결과).
- `orca orchestration worker-start --spec-file <지시문> --agent <claude|codex> --worktree new-top-level --repo path:<프로젝트 경로> --name <slug>-<작업id> --base-branch main --task-title "<slug> <작업id>" --json`
  → `am task set <slug> <id> --status dispatched --dispatch <id> --worktree <경로> --branch <브랜치>`. 그다음 **턴을 끝낸다**(Orca가 깨운다, 폴링 금지).
- 시작이 실패하면 같은 명령을 다시 돌리지 않는다 — `failedStage`를 읽고 원인부터(`orca skills get orchestration --reference references/recovery-and-cleanup.md`).
- Orca가 없는 환경에서만 대안: `git worktree add` + `codex exec`/`claude -p` (승인 우회 플래그 없이).

### 끝난 작업 폴더 정리

- 구현·검수 워커의 `worker_done`을 받을 때마다 `orca orchestration worker-release --dispatch <id>`로 해당 터미널을 닫는다. 끝난 터미널이 쌓여 Mac CPU에 부하가 걸리는 것을 막는다.
- 작업 PR이 main에 합쳐지고 `am task set <slug> <id> --status done`까지 마치면, Mac과 Windows에 있는 해당 작업의 구현·검수 워크트리를 바로 정리한다. 진행 중인 작업 폴더, 개발 서버용 폴더(`*-devserver`), 원본 레포는 보존한다.
- 각 워크트리가 있는 기기에서 `git -C "<경로>" status --porcelain`을 실행한다. 변경 사항이 출력되거나 상태 확인에 실패하면 해당 폴더를 보존하고 경로와 이유를 보고한다.
- 상태 확인에 성공하고 출력이 비어 있는 워크트리는 `orca worktree rm --worktree "path:<경로>" --force --delete-branch`로 정리한다. Windows 워크트리를 정리할 때는 `--environment windows`를 붙인다. Orca는 병합을 확인한 로컬 브랜치만 삭제한다.

## 신뢰 계층 (이 순서로 검증 — 앞 단계가 실패하면 뒤로 가지 않는다)
1. **코드 구조·프로젝트 규칙**: 워커 워크트리에서 `git diff --stat main...HEAD` — 맡은 파일만, 커밋 형식(intaeng 커밋 훅).
2. **Lint·Test·CI**: `test_cmd` 직접 실행, `gh pr checks <번호>`. CI로 강제할 수 있는 검사는 CI에 둔다(intaeng `rules.yml` + 레포의 테스트 워크플로).
3. **AGENTS.md·CLAUDE.md 지침 — review.json 흐름**(T21, 2026-12-10): 검증 워커(다른 세션)가 reviewflow 4관점(정확성·테스트·보안/시크릿·프로젝트 규칙)과 검증자 재확인을 돌리고, 지적을 review.json의 findings에 바로 써 의도·아키텍처·테스트 평가를 더해 **자기 작업 폴더의 `.am-review/review.json`**에 쓴다(커밋 안 함·`.gitignore`, 지시문 템플릿·형식·평가 기준은 [리뷰 가이드](docs/review-guide.md)). 매니저는 `am review record <slug> <작업> --review-json <경로> --by <모델>:<검증 워커 dispatch id 전체, 예: ctx_1a2b3c> --head <40자리> --tests pass|fail|skip --security pass|fail|skip`을 먼저 `--dry-run`(쓰지 않고 검사·판정만)으로 본 뒤 판정·검증을 한 번에 기록한다. API가 있으면 qaflow `qa-api` 스모크.
   - 전체 판정 = 가장 나쁜 신호(위험 점수, 평가 3개, 지적 높음 → 🔴·중간 → 🟠·낮음 → 영향 없음). 검증자는 위험 점수보다 낮출 수 없다.
   - review 값은 판정에서 나온다 — **검증 내용(지적 높음·평가 🔴)으로 🔴이면 fail**, 위험 점수만으로 🔴이면 pass(판정은 🔴 그대로라 자동 병합 안 됨, 사람 병합). 보안 관점 높음 지적이 있으면 security는 fail.
   - 🟢/🟠 → 매니저가 PR을 ready로 바꾸고 병합 규칙대로. 🔴 → PR은 초안 유지, `am review show <slug> <작업>`(의도·아키텍처·판정 이유·지적 표, 🔴 이유가 위험 점수인지 검증 내용인지 표시)으로 사용자에게 보고.
4. **사용자 리뷰**: 승인 필요 작업과 중요한 변경만.

- **위험 판정**(T19 1단계, 2026-12-09): 검증이 통과하고 PR을 올려 PR 번호가 기록되면 `am review score <slug> <id>` — 최신 origin/main과 GitHub에 올라간 작업 브랜치(`origin/<브랜치>`)를 비교해 점수(🟢·🟠·🔴)를 `review_verdict`(PR 번호·head 커밋 포함)로 남긴다. PR의 head 브랜치·head 커밋·대상(main)이 맞지 않거나 올리지 않은 커밋이 있으면 판정하지 않는다. 점수는 `am/review_core.py`(입력은 `am/review.py`가 git에서 모음)만 계산하고 넣는 인수는 없다 — 바뀌는 것은 PR의 `risk:*` 라벨이 더 높을 때 등급뿐(아래 T23). 병합 직전에 커밋이 더 생겼으면 다시 매긴다(판정 뒤 head가 바뀌면 자동 병합 안 됨).
  - 자동 병합은 검증 판정(`am review record`, T22: `am review score`는 병합 명령을 안내하지 않음)이 출력하는 `gh pr merge <번호> -R <owner/repo> --match-head-commit <판정 head>` 형태로만 한다(API는 본문 `sha`). 셸이 실제로 실행하는 인수(`#` 뒤 주석 제외)가 정확히 이 형태(위치 인수 PR 하나, 고정 커밋 하나, 그 밖은 `--squash`·`--merge`·`--rebase`·`--delete-branch`·`--subject`·`--body`·`--body-file`만)일 때만 자동이고, `--admin`·`--auto` 등 그 밖의 모든 형태는 사람이 본다.
  - 검증 기록(`am task verify`)에는 검증자가 실제로 본 커밋을 `--head <40자리>`로 넣는다(T20) — 기록하는 순간 작업 브랜치를 GitHub에서 가져와 origin head와 다르면 거절한다. `--head`가 없으면 검증은 기록되지만 검증 head가 없어 자동 병합에는 쓰지 못한다(병합은 사람). 판정 head = 검증 head = 병합 명령 head일 때만 자동 — 검증 뒤 커밋이 올라오면 다시 매겨 🟢여도 다시 검증하거나 사람.
  - main을 바꾸는 다른 경로(`git push … x:main`·main에서 그냥 push·`--all`, `gh api graphql`의 `mergePullRequest`·`enqueuePullRequest`나 본문을 볼 수 없는 요청, GHES 주소(`https://<호스트>/api/graphql`)·`--hostname`의 mutation, `repos/<o>/<r>/merges`, `git/refs/heads/main` 변경)도 main 병합이며, 판정 head 고정을 확인할 수 없어 항상 사람이 본다.
  - 판정 순서: 고정 🔴 → 민감 → 설정 → 일반 코드 → 문서·테스트. 의존성 목록은 설정, 문서는 실행되지 않는 확장자만(실행 중 읽는 리소스 `src/main/resources/` 등의 `.txt`·`.md`는 코드).
  - 규칙 파일(T21) = Claude가 실제로 읽는 파일: `CLAUDE.md`·`.claude/`, 그리고 origin/main의 `CLAUDE.md`(T22: 하위 폴더 포함)·`.claude/CLAUDE.md`가 `@경로` 줄로 불러오는 파일, 규칙 파일이 심볼릭 링크면 그 대상(T22, 레포 밖은 거부). 바꾸면 🔴(70점 이상). 이름이 `AGENTS.md`라는 것만으로는 규칙 파일이 아니다(이 레포·trova-app의 `AGENTS.md`는 `CLAUDE.md`가 불러오므로 🔴, trova-frontend의 `AGENTS.md`는 문서). PR에서 `CLAUDE.md`를 바꿔도 판정은 main 기준. `.codex/`는 민감.
  - (T23) `.claude` 같은 규칙 폴더 이름의 경로 자체(링크를 바꾸거나 새로 만드는 PR)와, 불러오기를 거쳐 간 중간 폴더 링크(링크 경로·링크 쪽 경로)도 규칙 파일(🔴).
  - 서비스 레포 점수 복사본(T23): 서비스 레포의 `.github/review/review_risk.py`는 `am review export`로 만든 복사본(첫 줄 `# review_risk version=… sha256=…`), Actions(`kit/service-review/`)가 PR마다 `risk:low|medium|high` 라벨과 판정 표 댓글을 남긴다(표시용, 머지 안 함). 병합 전 `am review copy-check <slug>`(같음·다름·없음·모름) — 복사본이 있는 레포에서 버전이 다르면 자동 병합하지 않고 맞추는 PR을 먼저 올린다. '모름'(로컬 레포가 없거나 git으로 읽지 못함)도 자동 병합하지 않고 읽기 원인(레포 경로·fetch)을 먼저 고친다. 서비스 레포 작업자는 복사본을 직접 돌리지 않는다(가드가 막음) — 로컬 실행은 매니저의 `am review score`로 대신한다. `am review score`/`record`는 PR의 `risk:*` 라벨과 매니저 위험 등급 중 **높은 쪽**을 쓰고 둘 다 기록한다(라벨이 없으면 경고 한 줄).
  - 고정 🔴: `REVIEW.md`·`.github/workflows/`·`CODEOWNERS`·점수 코드(`am/review.py`·`am/review_core.py`, 서비스 레포 복사본 `review_risk.py`)·검증 판정 코드(`am/verification.py`)·점수 설정(`config/review.json`, `.github/review-risk.json`)·`am/guard.py`·`am/state.py`. 그 밖의 배점·민감 경로는 `config/review.json`(가드 위치 레포의 origin/main에서 읽음), 레포별 추가는 그 레포 main의 `.github/review-risk.json`(고정 🔴·민감·설정 경로 더하기만).
  - 사용자가 문제 삼은 PR은 `am review flag <slug> --ref PR#n --note "..."`, 판정 기록 표는 `am review log`, 배점 보정은 `am review calibrate`.
- **LEARN — 배울 것**(T25 5단계, 2026-12-11): 검증 내용 🔴·사용자 반려(`am review learn … --rejected --note`)·문제 제기·수정 루프 뒤 병합이면 `am review learn <slug> <작업>`으로 '있었던 일' 한 줄과 규칙 초안(R-xx)을 만들어 사용자에게 그대로 보여 준다. 답을 받으면 `am review learn-set … --status approved|dropped --note`, 승인된 것은 그 레포 작업 워커의 REVIEW.md 초안 PR(고정 🔴 → 사용자 병합) 병합 뒤 `--status applied --ref PR#n`. 자세한 것은 [리뷰 가이드 'LEARN'](docs/review-guide.md#learn--배울-것-제안과-반영-t25-5단계-2026-12-11), 사용자 쪽 안내는 같은 문서의 '사용자가 하는 코드리뷰'.
- **리뷰어 = 구현자 금지**: `am task verify`의 검증자는 다른 모델(쓸 수 없으면 같은 모델의 다른 세션 `<모델>:<dispatch id>`(예: `claude:ctx_1a2b3c`), 구현 dispatch와 달라야). 매니저 세션은 리뷰어가 될 수 없다(`claude:manager` 거부).
- 결과 기록: `am task verify <slug> <id> --by <검증자> --tests pass|fail --review pass|fail --security pass|fail --summary "..." --files <파일...>`
  — 셋 다 pass가 아니면 `review`·`done`으로 못 간다. `done`은 그 PR의 `merge_main` 승인도 있어야 한다(CLI가 막음).
- 자동 병합은 검증 판정(`am review record`, `source: review`)만 대상이다. 위험 점수만 있는 판정(`am review score`)이나 `am task verify`로만 기록한 2단계 이전 작업은 🟢여도 사람이 병합한다. `am task verify --review pass` 직접 입력은 검증 내용으로 🔴인 판정이 있으면 거절된다.
- 실패 → 먼저 `am task round <slug> <작업>`(이미 3번 실패면 종료 코드 1로 거절) → 같은 워커에 `orca orchestration send`로 고치게 한다(`dispatched` 유지). **수정 루프는 최대 3회(에이전트 교체 포함, 횟수는 작업에 붙어 이어진다)** — 넘으면 더 고치게 하지 말고 사용자에게 보고(`am review show`).
- 🔴 보고 형식: `am review show <slug> <작업>` 출력(의도·아키텍처·전체 판정과 🔴 이유·지적 표)을 그대로 보여 주고, 아래 승인 요청 형식으로 "병합할까요 / 고치게 할까요"를 묻는다.
- 검증 단계를 의도적으로 건너뛰지 않는다. 못 한 검사는 `skip`으로 기록하고 보고에 이유를 쓴다.

## 승인 정책
| 구분 | 내용 |
|---|---|
| **자동 진행** | 코드 읽기·분석, 승인된 작업 범위 안 코드 수정, 격리된 워크트리에서 개발, 테스트·린트·빌드, 코드 리뷰·오류 수정, 로컬 커밋 |
| **사용자 승인** (gate) | `repo_create` 레포 생성·공개 설정 · `push` 원격 push · `merge_main` main 병합 · `deploy` 배포 · `destructive_delete` 파괴적 삭제 · `db_change` 운영 DB 변경 · `credentials` 인증정보 접근 · `system_permission` 시스템 권한·전역 설치 · `paid_service` 유료 서비스 · `architecture_policy` 주요 아키텍처·서비스 정책 변경(ADR) · `spec` 요구사항 확정 |
| **자동 승인** (`auto_gates`, 선택) | 사용자가 레포 밖 `~/.config/agent-manager/guard.json`의 `"auto_gates"`에 적은 gate는 묻지 않고 진행하고, `project.json`에 자동 승인(`auto: true`, note "auto_gates 사용자 설정")과 "자동 승인 실행: <gate>(<ref>)" 이벤트를 남긴다. 파일·키가 없거나 빈 목록이면 전부 묻는다(기본). 알 수 없는 이름은 무시하고 경고(`am status <slug>`에 표시, 적용 중인 목록도 함께). 목록에서 빼면 자동 기록 승인은 더 이상 승인으로 치지 않는다 |
| **병합 등급** (T19, 2026-12-09) | `merge_main`이 `auto_gates`에 있어도 그 PR의 위험 판정으로 나눈다(T21: 검증 판정 `am review record`만, 위험 점수만이면 사람): 🟢 자동 병합 · 🟠 관찰 기간 동안 묻기(사용자가 `merge_auto`에 `"orange"`를 넣으면 자동) · 🔴·판정 없음·검증 통과 전·판정 뒤 커밋이 바뀜·병합 명령이 판정 커밋을 고정하지 않음은 항상 사용자. `merge_main`이 `auto_gates`에 없으면 🟢도 묻는다. 🟢가 아닌 PR의 `am approve <slug> merge_main --ref PR#n`은 사람 확인(Claude 확인 창, 작업자 차단+안내, Codex 차단)을 거치고 auto가 아닌 진짜 승인으로 남으며, 그때의 판정 head를 함께 기록해 승인 뒤 커밋이 바뀌면 그 승인은 쓰지 않는다. 판단은 `merge_auto_ok` 하나 |
| **금지** (승인으로도 불가) | 승인 우회 옵션(`--dangerously-skip-permissions`, `--dangerously-bypass-approvals-and-sandbox`, `--yolo`, `--no-verify`, main 강제 push), 인증정보 노출(`gh auth token`, 비밀값 출력), 관련 없는 프로젝트 무단 수정, 상태 파일 직접 수정, 검증 단계 의도적 생략 — `auto_gates`와 상관없이 금지 |

**사용자 전용 가드 설정 — `~/.config/agent-manager/guard.json`** (레포 밖, 가드 home 파일과 같은 폴더, 기기마다 사용자가 직접 만든다).
예시(사용자 지시 2026-11-20 "운영 배포·비용 빼고 묻지 말고 진행" — `deploy`·`paid_service`만 계속 묻는다):
```json
{"auto_gates": ["push", "merge_main", "destructive_delete", "db_change", "credentials", "system_permission", "architecture_policy", "repo_create", "spec"]}
```
- `opaque` 키도 여기에 둔다(`{"opaque": "allow", "auto_gates": [...]}`). 이 파일에 `opaque`가 없으면 레포 안 `config/guard.json`의 `opaque`를 하위 호환으로 읽는다.
- `merge_auto` 키(T19): 묻지 않고 병합할 위험 신호 목록. 없으면 `["green"]`. 관찰 기간(판정 뒤 병합된 코드 PR 10건, `am status`에 표시)이 끝나면 매니저가 `am review log`로 보고하고 🟠 추가를 제안한다 — 넣는 것은 사용자(`{"merge_auto": ["green", "orange"]}`). `"red"`는 넣어도 무시. 레포 안 `config/guard.json`의 `merge_auto`는 읽지 않는다(`auto_gates`와 같은 이유).
- **레포 안 `config/guard.json`의 `auto_gates`는 무시**하고 `am status`에 경고한다.
  - 왜 레포 밖인가: 레포 안 파일은 `git reset`·`checkout`·`restore` 경로 지정·`stash pop`·`merge`/`rebase --abort`·연결된 작업 폴더 등 끝없는 git 간접 경로로 되돌릴 수 있어 하나씩 막을 수 없다. 레포 밖 파일은 git이 건드리지 못한다.
  - 기기마다 따로라서 새 기기에서는 사용자가 다시 만든다(그 기기에서는 만들기 전까지 전부 묻기 — 안전한 기본값).
- **`~/.config/agent-manager` 폴더 전체가 사용자 전용**이다(`guard.json` 설정, `home` 가드 위치 기록, 감사 로그). 그 안 파일·폴더의 쓰기·삭제·이동·링크(리다이렉트, `cp`, `mv`, `rm`, `unlink`, `rmdir`, `shred`, `ln`(링크 원본·대상 모두), `dd of=`, `tee`, `sed -i`, `truncate`, `touch`, Edit/Write)는 `auto_gates`와 상관없이 일반 Claude는 확인 창을 띄우고 Codex는 차단한다. Claude 작업자(Orca 워커)에서는 Edit·Write를 포함해 차단과 안내로 바뀐다(아래 '실행 시점 강제'). 경로는 `~`·절대·상대·심볼릭 링크·`..`·대소문자를 모두 정규화해 비교하고, 그 폴더를 담은 상위 폴더(`~/.config`, `~`)를 지우거나 옮기는 것도 같다. 글롭(`*`·`?`·`[ ]`)은 확정할 수 없으므로 글롭 앞 폴더까지로 넓혀 보수적으로 확인한다. 읽기는 그대로 허용.
- PowerShell 쓰기 cmdlet과 기본 별칭(`New-Item`/`ni`, `Set-Content`/`sc`, `Add-Content`/`ac`, `Out-File`, `Copy-Item`/`cp`/`copy`/`cpi`, `Move-Item`/`mv`/`move`/`mi`, `Remove-Item`/`rm`/`del`/`ri`/`erase`/`rd`, `Rename-Item`/`ren`/`rni`, `Clear-Content`/`clc`)도 같은 원칙: `-Path`·`-LiteralPath`·`-FilePath`·`-Destination`·`-Target`·`-Value`(`-Name:값` 형태 포함)·위치 인수 중 하나라도 사용자 폴더에 닿으면 확인/차단. `New-Item -ItemType SymbolicLink/HardLink/Junction`의 `-Target`(`-Value`)이 사용자 폴더면 `ln` 원본과 같다. `$HOME`·`${HOME}`·`$env:USERPROFILE`·`%USERPROFILE%` 표기도 home으로 본다.
- **가드 위치 기록(`home`)이 없을 때의 훅 동작**: 예전에는 조용히 통과했다(지우기만 하면 가드 전체가 꺼짐). 이제는 **항상 도구 실행을 막고**(`exit 2`) `python -m am setup`을 안내한다. 지금 폴더의 `am/guard.py`는 믿지 않는다(위조 가드가 될 수 있음).
  - 단 하나의 예외: 매니저 레포(`am/cli.py`가 있음) 루트에서 Bash로 정확히 `python -m am setup`(또는 `python3 -m am setup`)만 통과한다 — 새 기기 첫 설치용. 뒤에 다른 글자(`--install …`, `&& …`, 줄바꿈 …)가 붙거나 하위 폴더·다른 레포면 막는다.
  - 훅 명령이 바뀌었으므로 이미 설치한 프로젝트 레포는 `python -m am setup --install <경로>`로 갱신한다(이 레포의 `.claude/settings.json`은 갱신됨).

#### 알려진 한계 (위협 모델: 협조적 에이전트의 실수 방지 — 적대적 우회는 범위 밖)
위 원칙(사용자 폴더에 닿는 쓰기·링크는 확인, `home`이 없으면 막음)은 `tests/test_guard.py`의 원칙 표(`USER_FOLDER_TABLE`)와 `tests/test_cli.py`의 훅 테스트로 고정한다. 그 밖에 이론적으로 남는 우회는 하나씩 막지 않고 여기에 적는다.
- 경로를 실행 중에 만드는 경우: 셸 변수 조합(`d=~/.con; rm "${d}fig/…"`), 명령 치환, `find … -delete`·`xargs`로 넘긴 경로, 압축 해제·`git clone`·패키지 관리자의 쓰기 위치 — 변수·치환은 대체로 확인 쪽이지만 모든 조합을 보장하지 않는다.
- 다른 프로그램이 대신 쓰는 경우: 인터프리터 스크립트 파일 안의 쓰기(코드 문자열은 확인), 에디터·빌드 도구·사용자 정의 실행 파일.
- 실행 전에 없던 링크·폴더를 같은 명령줄에서 만든 뒤 그 경로로 쓰는 다단계 조합(링크 원본이 사용자 폴더인 `ln`·`New-Item` 링크 자체는 확인).
- `home`이 없을 때 통과시키는 `python -m am setup`은 지금 레포의 `am` 코드를 실행한다 — 매니저 레포로 보이게 꾸민 폴더에서 돌리면 그 레포를 가드 위치로 기록한다(사람이 새 기기에서 직접 돌리는 경우만 가정).
- Orca 작업 폴더의 프로젝트 판정은 그 폴더 git 설정의 `remote "origin"` 주소(`url`, `pushurl`이 있으면 그것까지)를 믿는다 — 주소가 모두 같은 레포일 때만 맞추고, `pushurl`이 `url`과 다른 레포면 관리 대상이 아니다. 작업자가 origin을 다른 관리 레포 주소로 바꾸면 그 프로젝트로 판정된다(그때 push도 실제로 그 레포로 가므로 그 프로젝트의 승인 규칙을 받는다). `insteadOf`·`pushInsteadOf` 주소 바꾸기, 포함한 설정 파일(`include`), 작업 폴더별 설정(`config.worktree`), `git push <주소>`처럼 이름 대신 주소를 직접 쓰는 경우는 읽지 않는다.
- 작업자 판정의 경로 규칙은 폴더 이름(`orca/workspaces`)만 본다. 잘못 맞아도 확인 창이 차단으로 바뀔 뿐 허용이 넓어지지는 않는다.
- 코디네이터 판정은 `run-current`의 `coordinator_handle`이 자기 터미널이면 워커 목록을 보지 않는다. 하위 작업자를 띄운 진짜 워커의 터미널에 새 run이 묶이면 그 워커도 코디네이터로 보여 차단 대신 확인 창에서 멈출 수 있다(허용이 넓어지지는 않음 — 사람이 확인 창을 보거나 매니저가 그 워커를 깨운다).
- 등록된 테스트 명령의 부분 실행과 크롬 캡처 허용은 실행될 코드(작업 폴더의 빌드 파일·열리는 HTML의 스크립트)를 읽지 않는다 — 예전처럼 작업 폴더 코드를 믿는 범위 안이다.
- Git Bash(MSYS)는 `/`로 시작하는 인수를 윈도우 경로로 바꿀 수 있다 — `findstr /c/Users/...`처럼 옵션과 경로가 겹치는 형태는 가드가 보는 글자와 실제 실행 인수가 다를 수 있다(가드는 받은 글자 그대로 판정).
- 이런 우회의 뒤에는 Claude Code·Codex 자체 권한 검사가 있다.
- Bash 검증 줄의 모든 단계가 읽기 전용이면 작업 트리 밖의 reviewflow 결과도 확인 없이 읽고 `guard-allowed.log`에 기록한다. 같은 줄에서 대입한 경로 변수, `sed -n`과 `awk`의 단순 필터·집계, 끝의 `docker info >/dev/null 2>&1 && echo docker=yes`만 알아보며 동적 파일명의 실제 값과 복잡한 식은 확인할 수 없다.
- `run=$(bash …/review.sh collect 1)`은 실행 후에야 결과 경로를 알 수 있어 뒤의 파일 읽기까지 한 번에 허용하지 않는다. collect를 먼저 실행하고 출력된 경로로 읽는다. Orca 작업 목록을 확인할 수 없으면 일반 Claude 확인 창을 사용한다.
- 디자인 검색은 지정한 Python 소스의 해시와 형제 항목 이름을 검사한다. `__pycache__`와 `tests` 디렉터리 내부의 파일은 검사 범위에 포함하지 않는다.
- 자동 병합 판단(`merge_auto_ok`)의 점수 복사본 확인은 fetch하지 않고 이 기기의 origin/main 원격 추적 브랜치를 읽는다(가드 훅 안에서도 불려 네트워크를 쓰지 않으려고) — 다른 곳에서 main의 복사본이 바뀌었는데 아직 fetch하지 않았으면 예전 복사본으로 판단한다. `am review score`·`record`가 그 직전에 fetch하므로 보통은 최신이고, 병합 전 `am review copy-check`는 fetch 뒤에 본다.
- `am task set --status done`의 `merge_main` 요구와 단계 전환의 `spec`·`repo_create` 요구도 목록에 있으면 자동 기록 승인으로 충족된다(`merge_main`은 `merge_auto_ok`일 때만 — 위 '병합 등급'). 판정 뒤 head 비교는 이 기기의 로컬 브랜치와 원격 추적 브랜치만 본다(다른 곳에서 올리고 fetch하지 않은 커밋은 모른다). 대상 PR을 알 수 없는 병합(`gh pr merge` 번호 없음, 로컬 `git merge`로 main에 합치기)은 판정을 찾을 수 없어 항상 묻는다. `am require <slug> <gate>`도 목록에 있으면 통과(종료 코드 0, 기록은 안 남김).
- **예외 — 승인 기록을 되돌릴 수 있는 git 명령**: 상태 파일(`projects/*/project.json`·`.am/`)을 담은 작업 트리(이 매니저 레포)를 통째로 되돌리는 git 명령(`reset --hard`·`reset --merge/--keep`·`clean -f`·`stash`·`checkout -f`·`switch --discard-changes`·`checkout -- .`)은 `destructive_delete`가 목록에 있어도, 예전 승인 기록이 있어도 매번 사람이 본다(Claude 확인 창, Codex 차단). 서비스 레포에서는 그대로 자동. 사용자 설정 보호는 이 분기에 기대지 않는다(레포 밖이라).

### 실행 시점 강제 — `am guard`
프로젝트 레포와 이 레포의 `.claude/settings.json` PreToolUse 훅이 **도구가 실행되기 전에** `am/guard.py`를 부른다.
- Bash 읽기 명령에서는 같은 줄의 독립적인 리터럴 경로 대입(`B`, `S`, `f`, `folder` 등)을 인수에 치환해 다시 검사한다. 셸 특수 변수와 혼동할 수 있는 이름, 상속된 환경 변수, 동적 값은 확인 대상으로 둔다. `awk '/시작/,/끝/' 파일`처럼 동작문이 없는 범위 필터도 허용한다.
- ui-ux-pro-max 2.15.0의 지정된 설치 경로와 검색 코드 SHA-256이 일치하면 단독 Python 검색의 화면 출력 옵션을 허용한다. 저장·미리보기 옵션은 사람이 확인한다.
- **작업자에서는 확인 창 대신 차단 + 안내**(사용자 지시 2026-12-01): Claude에게 '사람 확인'(확인 창)이 필요한 경우, 현재 터미널이 Orca의 진행 중인 워커로 확인되면 확인 창을 띄우지 않고 막는다(종료 코드 2). Orca 작업 폴더(`…/orca/workspaces/…`) 경로만으로는 작업자로 보지 않는다 — 사람이 쓰는 매니저 세션도 작업 폴더에서 돈다(2026-12-04). 단 워커 조회가 실패(시간 초과·CLI 없음·응답 오류)해 알 수 없을 때는 작업 폴더 경로면 차단 + 안내로 본다(부하 때 진짜 워커가 확인 창에서 멈추지 않게). 메시지에 막힌 이유와, 명령을 나누는 방법, `orca orchestration ask`로 매니저에게 보낼 질문 문장을 함께 준다. 질문에는 막힌 명령 원문 대신 사유(기록용 이름·사유 요약)만 작은따옴표로 넣어 그대로 실행된다. `orca orchestration ask`·`reply`·`send`의 따옴표 본문은 위험 단어 검사에서 빼되, `$`·백틱이 든 큰따옴표(치환이 실행됨)는 그대로 본다. 작업 폴더에서 '확인 없이 실행'한 기록은 상태 파일(`project.json`)이 아니라 추가 전용 `~/.config/agent-manager/guard-allowed.log`에 남긴다(여러 작업자가 동시에 상태 파일을 고쳐 쓰다 승인이 사라지지 않게). 승인 관문 기록은 그대로 상태 파일에 남는다. 셸 명령뿐 아니라 Edit·Write·`am approve`도 같다. 매니저 세션(이 레포 루트 등 작업 폴더가 아닌 곳)의 확인 창, 금지 항목·승인 관문(`deploy`·`paid_service` 등)의 차단은 그대로다.
- **Orca 작업 폴더도 관리 대상 프로젝트로 알아본다**: 원래 레포 경로(`.am/local.json`, 맥·윈도우 대소문자 무관)로 못 찾으면 작업 폴더의 git origin 주소(GitHub `owner/name`)를 `projects/*/project.json`의 `repo`와 맞춘다. 그래서 작업 폴더의 `git push`도 그 프로젝트의 승인·`auto_gates`로 판정한다. github.com이 아닌 주소·비슷한 이름·`repo`가 비어 있는 프로젝트는 맞추지 않는다(지금처럼 '관리 대상이 아닌 저장소').
- **매니저 레포 작업 폴더 여러 개**(2026-12-04): 같은 저장소의 다른 git worktree(예: 대장 폴더) 중 등록 기록(`.am/local.json`)이 있는 곳을 매니저 폴더로 본다(등록 기록 없는 매니저 레포 개발 작업자 폴더는 아님 — 그 폴더의 `git stash`·`reset --hard`도 상태 파일 보호 대상이 아니다). 그 폴더의 `am/`이 git 추적·미수정이고 **가드 위치 HEAD 또는 원격 main의 am과 같을 때만** 거기서 `python -m am`을 허용한다(상태는 그 폴더 것). 다르면 "이 폴더의 am이 main과 다릅니다 — main의 am을 반영하세요"로 막힌다 — 매니저가 병합 뒤 그 폴더에 main의 am을 반영한다. 프로젝트 판정은 모든 매니저 작업 폴더에 등록된 프로젝트를 합쳐서 한다 — 승인·요청 기록은 그 프로젝트를 `.am/local.json`에 등록한 폴더의 `project.json`에 남는다.
- **등록된 테스트 명령의 부분 실행**: 프로젝트 `test_cmd`(예: `./gradlew test`) 뒤에 `--tests <패턴>`·`-i`/`--info`·`--no-daemon`만 붙은 형태는 같은 명령으로 본다 — 테스트 이름 속 단어(push·merge 등)를 위험 신호로 읽지 않는다. 뒤에 `2>&1 | tail`·`grep`·`head` 같은 읽기 파이프는 그대로 허용되고, 다른 명령을 이어 붙이면 그 부분은 따로 검사한다.
- **안드로이드 출시 빌드**(2026-12-05): gradlew 허용 작업에 `bundleRelease`·`assembleRelease`·`bundleDebug`·`assembleDebug`도 있다(`gradlew.bat`·`-p android` 포함, 조건은 test·build와 같음 — 추적·미수정 gradlew와 빌드 입력, 작업 폴더 안). 서명은 레포 밖 키와 gitignore된 `keystore.properties`로 Gradle이 한다. 업로드 작업(`publish*` 등)·`-P`/`-D` 속성 인수(서명 비밀번호)·init 스크립트는 지금처럼 확인한다. 위험 신호의 `eas`는 낱말로만 본다(`assembleRelease` 속 글자로 막히던 문제, 2026-12-07). Orca가 작업 폴더를 만들 때 남기는 `fetch --no-tags origin +refs/heads/main:refs/remotes/origin/main` 기록도 믿을 수 있는 원격 main으로 본다.
- **에뮬레이터 adb**(2026-12-07): 설치된 SDK의 adb(PATH의 `adb`, 홈 아래 SDK `platform-tools`, 홈브루·시스템 설치 — 지금 OS의 절대 경로, Bash에서는 `C:/…` 슬래시 표기)를 작업자 포함 확인 없이 허용한다 — 기기 지정 없이(또는 `-e`로) 쓰는 읽기(`devices`, `logcat -d`, `shell getprop`·`pm list`, `dumpsys`는 서비스 이름만·`-l`·알려진 읽기 인수(`activity top`, `package <패키지>` 등)만 — 허용 목록)와, `-s emulator-<숫자>`를 붙인 `logcat -c`(`--clear`)·그 밖의 인수가 붙은 `dumpsys`(`battery unplug`·`deviceidle force-inactive`·`batterystats --reset-all` …), 작업 폴더 안 `.apk` `install`, `uninstall`, `shell am start|force-stop`·`monkey -p <패키지> 1`·`pm disable-user|enable`·`input`·`screencap`, `exec-out screencap -p > 작업 폴더 안 파일`, 작업 폴더 안으로 `pull`. `-e`는 TCP로 붙은 기기 전체(무선 디버깅으로 붙은 실제 폰 포함)라 에뮬레이터 지정으로 보지 않는다 — `-e`로 바꾸는 명령(`install`·`uninstall`·`input` …)은 확인. 실제 기기 시리얼·`-d`·원격 연결(`connect`·`tcpip`)·`push`·`root`·`remount`·`reboot`·`backup`/`restore`·목록 밖이거나 셸 문자(`;`·`&`·`|`·`` ` ``·`$(`·`>`·`<`, 따옴표 속 줄바꿈·CR)가 든 `shell` 명령, `logcat`의 목록 밖 옵션(`-f`·`-G`·`-r` …, `-`로 시작하는 말은 태그 필터로 보지 않음)은 지금처럼 확인한다. `findstr`은 `grep`처럼 파이프 뒤 읽기 필터로만 허용 — 검색어 하나(또는 `/c:검색어`)와 `/` 옵션뿐일 때, 파일 인수·`/f:`·`/g:`·`/d:`가 붙으면 확인.
- **코디네이터 터미널**(2026-12-07): 작업자 판정 전에 `orca orchestration run-current`로 이 터미널이 묶인 run의 코디네이터(`coordinator_handle`)인지 보고, 맞으면 작업자가 아니다(확인 창 유지). 워커 목록은 진행 중인 터미널 상태(`active`·`retained`)만 읽어, 끝난 워커 수백 개 때문에 시간 초과('모름' → 작업 폴더 경로로 차단)가 나지 않게 한다.
- **크롬 헤드리스 캡처**: 설치된 크롬(`/Applications/…`, `C:/Program Files/…`, PATH의 `google-chrome` 등)을 `--headless`와 `--screenshot=`·`--print-to-pdf=` 하나로 부르고, 출력이 작업 폴더나 같은 작업 폴더 이름의 작업자 임시 폴더(시스템 임시 폴더 아래 `…/<작업 폴더 이름>/<아무 세션>/scratchpad/…` — 작업 폴더 이름만 맞추고 세션 id는 보지 않는다) 안, 여는 주소가 `file://<작업 폴더>`·`http://localhost`·`127.0.0.1` 하나뿐이면 허용한다. 크롬 경로는 지금 OS의 절대 경로여야 하고(맥·리눅스의 `C:/Program Files/…`, 윈도우의 `/Applications/…`는 작업 폴더 안 상대 경로로 풀리므로 거부) `..`·링크를 풀어 설치 위치인지 본다. 알려진 화면 옵션(창 크기 등) 밖의 옵션, 외부 주소, 작업 폴더 밖 출력, 다른 작업 폴더의 scratchpad, 작업 폴더 안의 `./chrome`은 지금처럼 확인한다.
- 이 레포의 `.claude/settings.json`은 Bash를 확인 창 없이 허용한다(사용자 지시 2026-11-20). 가드 훅이 먼저 돌므로 금지·승인 관문·위험 신호 확인은 그대로다.
- 금지 → 차단. 승인 필요 → `project.json`에 맞는 승인(`--ref`까지)이 없으면 차단하고, 승인 요청(명령·영향 범위·위험)을 기록한다.
- 실행 내용을 미리 다 알 수 없는 명령(opaque)은 **위험 신호가 없으면 확인 창 없이 허용하고 기록**한다(사용자 지시 2026-11-18). 명령에 배포·삭제·외부 전송·비밀값 파일·승인 조작 등 위험 신호가 보이거나, 실행할 명령이 변수·동적 코드로 정해지거나 셸이 표준입력을 실행하면 일반 Claude는 확인 창을 띄우고, Claude 작업자는 차단하고 매니저 문의 방법을 안내하며, Codex는 차단한다. `~/.config/agent-manager/guard.json`(없으면 레포 안 `config/guard.json`, 하위 호환)의 `"opaque": "ask"`로 예전 확인 방식으로 되돌릴 수 있다(둘 다 없으면 `allow`). 금지·미승인 작업·승인 기록·파일 편집 검사는 그대로다. 두 설정 파일 모두 사용자만 직접 바꾼다(레포 안 파일은 에이전트 수정·삭제 금지, 레포 밖 파일은 Claude 확인·Codex 차단).
- `am approve`는 에이전트가 스스로 기록할 수 없다 — Claude는 권한 창에서 사용자가 직접 확인, Codex는 차단(사용자가 `! python -m am approve ...`).
  예외: `auto_gates`에 있는 gate는 승인 관문이 차단·확인 대신 허용되고(자동 승인 기록을 남김), 그 gate의 `python -m am approve`(이 매니저 레포의 am)도 확인 창 없이 기록된다(`auto` 표시). 목록에 없는 gate(예: `deploy`·`paid_service`)는 지금처럼 사용자 확인. 금지 항목과 그 밖의 위험 신호 검사는 그대로다.
- 매니저 세션이 지금 작업 폴더 밖(다른 프로젝트 레포) 파일을 고치면 차단 → 매니저는 위임만 한다.
- 훅이 막으면 우회하지 말고, 메시지의 승인 요청을 그대로 사용자에게 보여 준다.
- **위협 모델**: 가드는 협조적인 에이전트의 실수를 막는 장치다. 인터프리터 밖에서 문자열을 일부러 쪼개 위험 단어를 숨기는 적대적 우회까지 막지는 못한다(그 뒤에는 Claude Code 자체 권한 검사가 있다). 대신 코드 실행 지점 — 인터프리터 코드 문자열(`python -c`·`node -e`·`php -r`·`pwsh -c` 등), 셸·인터프리터의 표준입력 프로그램, `eval`, 명령 실행 옵션(`sed e`, `git -c alias.*='!…'`, `rebase --exec` 등) — 은 내용과 상관없이 확인한다(일반 Claude 확인 창, Claude 작업자는 차단과 안내, Codex 차단).

### 승인 요청 형식 (사용자에게) — 개발을 모르는 사람도 한 번 읽고 답할 수 있게
제목 한 줄 + 표. **인용 블록(`>`)·기울임(`*…*`)·긴 문단을 쓰지 않는다** — 터미널에서 흐리거나 기울어져 읽기 어렵다(사용자 피드백 2026-11-10).
```
## 승인 요청 — <하려는 일을 쉬운 말 한 문장>

| 항목 | 내용 |
|---|---|
| 왜 필요해요 | <한 문장> |
| 승인하면 | <실제로 일어나는 일> |
| 승인 안 하면 | <대신 어떻게 되나> |
| 되돌릴 수 있나요 | <예 / 어려워요 / 안 돼요 + 한 줄> |
| 추천 | **<승인 / 보류 / 다른 방법>** — <이유 한 줄> |

실행할 명령: `<명령 그대로>`
답: "승인" 또는 "보류"
```
- **한 번에 하나만 묻는다.** 여러 개면 번호를 붙여 따로 쓰고, 각각 승인/거절할 수 있게 한다.
- 선택지가 있으면 AskUserQuestion(없으면 번호 목록)으로 — 선택지 이름도 쉬운 말로("GitHub에 올리기", 아니라 "push").
- **쓰지 않는 말**(꼭 필요하면 괄호로 풀이): gate 이름(`merge_main` 등), ref, PR#, fast-forward, 기본 브랜치, 원격, refspec, CI, 워크트리, 커밋 해시.
  대신: "완성본(main)에 합치기", "GitHub에 올리기", "자동 검사", "작업 폴더".
- 가드 메시지의 "하려는 일·영향 범위·위험"은 이미 쉬운 말이다 — 그대로 옮기고, 기록용 이름은 사용자에게 보이지 않는다.
- 답을 받으면 `am approve <slug> <gate> [--ref ...] --note "<사용자 답 요약·날짜>"`.

## 결과 보고 (작업·프로젝트가 끝날 때, 또는 멈출 때)
`python -m am report <slug>`를 바탕으로 이 칸을 모두 채운다(빈 칸은 "없음"):
수행한 에이전트 · 변경한 파일과 기능 · 테스트·리뷰 결과 · 실패·미해결 · 자동 진행한 작업 · 사용자 승인이 필요한 작업(명령·영향 범위·위험).

## 중단·이어하기
- 상태가 바뀔 때마다 `am`으로 바로 기록하고, 이 레포에 커밋한다(`projects/` 변경). 원격 push는 승인 후.
- 끊긴 뒤 새 세션은 "세션 시작할 때"만 하면 이어진다. Orca dispatch가 남아 있으면 `orca orchestration worker-show --dispatch <id>`.

## 이 레포 개발
- main은 GitHub 보호 규칙으로 잠겨 있다(2026-11-10 승인): PR로만, CI 2개(Ubuntu·Windows) 통과 필수, 강제 push·삭제 금지, 관리자도 예외 없음.
- **상시 승인(2026-11-10)**: 이 레포에 한해 main이 아닌 작업 브랜치 push와 PR 만들기는 묻지 않는다(`push --ref work-branches`). 올리기 전에 비밀값 검사는 매번 한다. **main 병합은 PR마다 승인.** 다른 서비스 레포에는 적용하지 않는다.
- 테스트: `python -m unittest discover -s tests` (CI: `.github/workflows/test.yml`)
- 의존성 없음(Python 표준 라이브러리만). 비용 0원 — 유료 API·서비스를 넣지 않는다.
- 이 레포도 `projects/taeng-agent-manager`로 등록돼 같은 승인 규칙을 받는다.
