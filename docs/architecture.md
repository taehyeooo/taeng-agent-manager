# agent-manager MVP 아키텍처

작성 2026-11-09. 목표: Orca에서 이 레포를 열고 서비스 아이디어를 말하면, 매니저가 기획 → 레포 → 개발 위임 → 테스트·리뷰 → 보고까지 관리한다.

## 1. 조사한 환경 (2026-11-09, Windows 11)
| 도구 | 상태 |
|---|---|
| Claude Code | 2.1.319 — 사용 가능, taeng-marketplace 플러그인 설치됨 |
| Codex CLI | 0.167.0 — 2026-11-09 사용자 승인 후 설치·로그인(ChatGPT). PowerShell 실행 정책 CurrentUser RemoteSigned(승인). intaeng 0.6.0 플러그인 설치(승인) — design-flow 등 11개 스킬 사용 가능. `pre_tool_use` 훅 지원 |
| Orca | 1.4.253 — 실행 중, runtime ready. `orchestration`(task·dispatch·worker·gate), `worktree create`, `agent launch --agent codex\|claude` |
| GitHub CLI | 2.102.0 — taehyeooo 로그인됨 |
| git / python / node | 2.55 / 3.14 / 24 |

## 2. 재사용 vs 새로 만드는 것
| 필요한 기능 | 담당 | 비고 |
|---|---|---|
| 아이디어 → PRD → spec(R-ID) → plan, 객관식 정책 질문 | **intaeng** feature-spec | 경로 지정 가능 → `projects/<slug>/docs/`에 쓴다 |
| 프로젝트 레포의 규칙·지식베이스·커밋 훅·CI | **intaeng** knowledge-base | 새 레포마다 설치 |
| 이슈 → 브랜치 → 워크트리, 자율 모드 권한 묶음 | **intaeng** start-task | |
| 작업 지시문(맡은 파일·테스트 먼저·초안 PR까지·머지 금지) | **`docs/delegate-template.md`**(T22) | 채워서 Orca 워커에 `--spec-file`로 넘긴다. intaeng delegate-pr은 Codex용으로 남아 있을 뿐 쓰지 않는다 |
| PR 마무리·순서대로 머지·워크트리 정리 | **intaeng** wrap-up, merge-train | 머지는 승인 후 |
| 레포 안 인계(now.md)·이어하기 | **intaeng** resume | |
| 요구사항 구현 점검 | **intaeng** spec-check | 완료 보고의 근거 |
| 코드 리뷰(4관점 + 검증) | **reviewflow** | Claude 전용 → Codex 매니저는 Claude 워커로 |
| API 스모크·QA 데이터·시나리오 | **qaflow** | 서버·앱이 생긴 프로젝트에서 설정 후 |
| 커밋 메시지 가드·배포·로컬 서버 | **devflow** | 배포는 승인 후 |
| Claude/Codex 워커 실행·워크트리 격리·완료 보고·질문 | **Orca** orchestration | 새로 만들지 않음 |
| **여러 프로젝트의 단계·승인 기록·작업 배정** | **새로: `am` CLI** | intaeng은 레포 하나 단위라 없음 |
| **다른 노트북에서 복원** | **새로: `am restore`** | Orca 상태는 기기 로컬이라 없음 |
| **매니저 규칙(Claude·Codex 공통)** | **새로: AGENTS.md** | CLAUDE.md는 `@AGENTS.md` |

## 3. 구조
```
taeng-agent-manager/            ← Orca에서 여는 매니저 레포
  AGENTS.md / CLAUDE.md         매니저 규칙 (Codex는 AGENTS.md, Claude는 CLAUDE.md → AGENTS.md)
  am/                           CLI (Python 표준 라이브러리만) — python -m am
  projects/<slug>/project.json  프로젝트 상태: phase·repo·test_cmd·approvals·tasks·history  (git 공유)
  projects/<slug>/docs/         기획 중 spec·plan (레포 생성 전에도 다른 기기에서 보임)
  .am/local.json                기기별 경로(workspace_root, slug→로컬 경로)  (git 제외)

<workspace>/<slug>/             ← 프로젝트마다 별도 GitHub 레포 (intaeng 지식베이스 설치)
  └ Orca 워크트리들             ← 작업마다 하나, 워커(claude/codex)가 PR까지
```

```
사용자 ──아이디어──▶ 매니저(Claude 또는 Codex, 이 레포)
                      │ am new / approve / phase / task         (상태 = projects/*.json)
                      │ intaeng 기획 → spec·plan
                      │ [승인] gh repo create → intaeng 지식베이스
                      ▼
            orca orchestration worker-start --agent codex|claude --worktree new-top-level
                      │                      (프로젝트 레포의 새 워크트리, PR까지, 머지 안 함)
                      ▼ worker_done
            매니저 검증: test_cmd · diff 범위 · reviewflow → [승인] main 병합 → am task done
```

## 4. 상태 모델
- phase: `planning → spec_ready → repo_ready → developing → done` (+ `paused`).
  `spec_ready`는 승인 `spec`, `repo_ready`는 승인 `repo_create`와 기록된 repo가 있어야 들어간다(CLI가 막음).
- approvals: `{gate, ref, note, at}` 누적. 다른 세션·다른 에이전트가 "이미 승인됐나"를 대화 기억 없이 안다.
- tasks: `{id, title, agent, status(todo|dispatched|review|done|failed|blocked), branch, worktree, pr, dispatch, note, files, verification}`.
  `review`·`done`은 `verification`(tests·review·security 모두 pass, 구현 모델과 다른 검증자)이 있어야 하고, `done`은 그 PR의 `merge_main` 승인도 있어야 한다.
  사람 승인이 없으면 `merge_auto_ok`(아래 판정 🟢 등)일 때만 자동 승인으로 `done`이 된다. `done`으로 바뀔 때 `merged_at`(GitHub의 `mergedAt`, 못 읽으면 기록 시각 + `merged_at_estimated`)을 남긴다.
  이미 `done`인 작업은 `--note` 같은 다른 필드만 고칠 때 검사하지 않는다(PR 번호를 바꿀 때는 검사).
- tasks[].review_verdict (T19 1단계, 2026-12-09): `am review score <slug> <작업id>`가 `am/review.py`로 계산해 남긴 위험 판정
  `{version, score, grade(green|orange|red), alt_grade, reasons[[점수, 이유]], pinned, kind(pinned|sensitive|config|code|code-small-tested|docs), base_sha, head_sha, pr, files, lines, at, source:"risk-only"}`.
  비교는 `git fetch origin main <브랜치>` 뒤 `origin/main...origin/<브랜치>`(로컬 브랜치가 GitHub와 다르면 오류). 작업에 PR 번호가 있으면 `gh pr view`로 PR의 head 브랜치·head 커밋·base(main)를 확인하고, 다르면 판정을 남기지 않는다.
  판정 순서는 고정 🔴 → 민감 → 설정 → 일반 코드 → 문서·테스트. 레포 설정(`.github/review-risk.json`)은 origin/main에서만 읽고 고정 🔴·민감·설정 경로·민감 문서(`sensitive_docs`)를 더하기만 한다. 점수를 넣는 인수는 없다.
  고정 🔴(배점·보정과 상관없이 100점): `REVIEW.md`, `.github/workflows/`, `CODEOWNERS`, 점수 코드 `am/review.py`·`am/review_core.py`(T23), 검증 판정 코드 `am/verification.py`(T20), 서비스 레포의 점수 코드 복사본 `review_risk.py`(어느 폴더에 있든 — 4단계에서 `.github/review/`에 둔다, T20), 점수 설정 `config/review.json`·`.github/review-risk.json`, `am/guard.py`, 상태 코드 `am/state.py`(T21).
  (T20) 실행되지 않는 문서(`.md`·`.txt`·이미지 등)는 경로에 민감 단어가 있어도 민감이 아니다 — 규칙 파일(T21, 아래)과 `sensitive_docs`에 나열된 문서(모든 레포의 `CLAUDE.md`·`.claude/`·`.codex/`, 매니저 레포의 `docs/tool-security-review.md`·`docs/design-guide.md`·`docs/marketing-guide.md`·`docs/architecture.md`, 레포 설정이 나열한 문서)만 민감.
  규칙 파일(T21: `CLAUDE.md`·`.claude/`·main의 `CLAUDE.md`가 불러오는 파일)을 바꾼 PR은 새 파일이어도 `points.agent_rules`(70, 🔴). 기존 민감 파일 수정 가산(`sensitive_modified`, T20 보정 10→5)은 실행되는 파일이나 에이전트 규칙 파일을 고쳤을 때만. `docs/` 아래 `.sql`은 마이그레이션으로 보지 않는다. 의존성 목록(`*requirements*.txt`·`constraints*.txt` 등)은 설정. 매니저 레포는 `am/*.py` 전부 민감이고, 테스트에서 지운 줄이 더한 줄보다 50줄 넘게 많으면 +20(최소 🟠, 공통 파일의 `repos.<이름>.points`).
  테스트로 보는 것은 테스트 소스 루트(`src/test/`·`src/androidTest/`, 레포 루트의 `tests/`·`test/`·`__tests__/`), `*.test.*`·`*.spec.*`, 그리고 파일 이름 형태(`*Test.kt|java`, `*Tests.*`, `*_test.*`, `test_*.py`) — 단 파일 이름 형태는 운영 소스 루트(`src/main/`, `app/`, 테스트 루트가 아닌 `src/`)에서는 코드(T20). 운영 코드 속 `test/` 폴더는 일반 코드.
  대안 기준(민감·설정 아님, 50줄 이하, 테스트 함께 → 🟢)은 `config/review.json`의 `small_tested_green`(기본 false)이 true일 때만 판정에 쓰고, 보정 표에는 늘 함께 보인다.
  공통 기본값·배점(`config/review.json`)은 가드 위치 레포(`~/.config/agent-manager/home`)의 origin/main, 없으면 HEAD에서 읽는다(작업 트리 파일은 커밋된 적이 없을 때만).
  병합 전에 바뀐 설정으로 보정 표를 보려면 `tests/test_calibration_local.py`(이 기기의 실제 레포가 있을 때만, 없으면 skip — 읽기만, fetch 없음).
  `review_flags[{note, at}]`: 사용자가 문제 삼은 PR(`am review flag`).
- (T21 2단계, 2026-12-10) `review_verdict.source`: `"risk-only"`(위험 점수만, `am review score`) 또는 `"review"`(검증 판정, `am review record`).
  `am review record <slug> <작업> --review-json <경로> --by <모델>:<검증 워커 dispatch id 전체, 예: ctx_1a2b3c> --head <40자리> --tests … --security …`가
  검증 워커의 `.am-review/review.json`을 검사(형식·길이·`head_sha` = `--head` = 다시 계산한 origin 작업 브랜치 head, `pr` = 작업 PR,
  `reviewer` = `--by`, 리뷰어 ≠ 구현자 — `check_reviewer`, 구현 dispatch들(`dispatch`·`past_dispatches`)과 다른 세션)하고, 위험 점수를 다시 계산(fetch 포함)해
  가장 나쁜 신호로 전체 판정을 낸다: 위험 점수 등급, 평가 3개(의도·아키텍처·테스트), 지적(높음 → 🔴, 중간 → 🟠, 낮음 → 영향 없음, 위치가 바뀐 파일 밖이어도 그대로).
  검증자는 위험 점수보다 낮출 수 없다. 검증 판정 추가 필드: `risk_grade`, `review_grade`, `red_cause`(🔴일 때 `"review"` 검증 내용 / `"risk"` 위험 점수만),
  `assessments`, `finding_counts{높음,중간,낮음}`, `dropped`, `reviewer`, `verdict_reasons`, `review_json{source, copy, sha256}`.
  검증 기록의 review 값은 판정에서 나온다: `red_cause == "review"`이면 fail, 아니면 pass(위험 점수만으로 🔴이면 pass이지만 판정은 🔴 그대로 → 사람 병합, 매니저 결정 2026-12-10 A).
  보안 관점 높음 지적이 있으면 security는 fail로 강제. `am task verify --review pass` 직접 입력은 검증 내용으로 🔴인 판정이 있으면 거절.
- `projects/<slug>/reviews/<작업>-<회차>.json`: `am review record`가 기록한 review.json 원본 복사본(회차는 1부터). `am review show`가 이것으로 🔴 보고(의도·아키텍처·판정 이유·지적 표)를 만든다.
- (T22, 2026-12-10) `am review record`: `--review-json`은 그 프로젝트 레포나 그 레포의 git worktree(검증 워커 작업 폴더)의 `.am-review/` 아래 파일만(링크·`..`를 풀어 비교, `.gitignore`).
  `--dry-run`은 모든 검사와 판정 계산을 하고 결과만 출력 — 상태 파일·복사본에 아무것도 쓰지 않는다. 기록은 메모리에서 모두 계산한 뒤 끝에서 한 번에 쓴다(중간 실패면 부분 기록 없음).
  findings의 추가 키(reviewflow의 `evidence`·`id` 등)는 받되 판정·보고에 쓰지 않는다. 병합 명령(`gh pr merge <n> -R <repo> --match-head-commit <head>`)은 검증 판정이 🟢/🟠이고 검증 통과일 때 record 출력에만 나온다(`am review score`는 안내하지 않음).
  `--dry-run`은 🟢/🟠여도 병합 명령을 출력하지 않는다("기록 후 안내" — 저장되지 않은 판정이다).
  `am review score`는 같은 head·같은 판정 버전(`version`)의 검증 판정(`source: review`)을, 새 위험 등급이 그 판정보다 나쁘지 않으면 덮어쓰지 않는다.
  head가 바뀌었거나, 판정 버전이 다르거나(다시 검증 기록 필요), 같은 head라도 main의 규칙·설정이 바뀌어 위험 등급이 더 나빠졌으면(검증자는 위험 점수보다 낮출 수 없다)
  새 위험 판정(risk-only, 사람 병합)을 남기고 예전 검증 판정 요약을 `superseded_review{invalid: true, version, grade, red_cause, head_sha, reviewer, at, reason}`로 표시한다(`state.supersede_reason`).
  규칙 파일(`review.rule_sets` → `files`·`dirs`·`missing`): 중간 폴더가 링크인 경로(`.claude -> tools/agent`, `@shared/rules.md`의 `shared`)도 풀어 실제 경로로 보고,
  `.claude/` 같은 규칙 폴더가 링크면 대상 폴더 아래 전체가 규칙(레포 밖 탈출 거부, `LINK_DEPTH` 단계까지). main에 아직 없는 불러오기 대상은 대소문자 무시로 비교한다.
  `am review show`는 내용 속 줄바꿈을 빈칸으로 바꿔 제목·표를 끼워 넣지 못하게 한다. `am task set --dispatch ""`(빈 값)는 거절(예전 dispatch 기록 보호).
- tasks[].fix_rounds (T21): 검증이 실패(tests·review·security 중 하나라도 fail)로 기록될 때마다 +1(`am review record`·`am task verify` 모두, 에이전트를 바꿔도 이어서). T22: skip만으로 pass가 아닌 경우, 같은 head에 같은 결과를 다시 기록한 경우는 더하지 않는다.
  `am task round <slug> <작업>`은 수정 요청 전에 부르고, 이미 3번(`MAX_FIX_ROUNDS`) 실패했으면 종료 코드 1로 거절 — 사용자에게 보고한다. `am status` "다음:"에 횟수·한도와 🔴 이유(위험 점수/검증 내용)가 나온다.
  `tasks[].past_dispatches`: dispatch를 바꿀 때 예전 구현 dispatch를 남긴다(리뷰어 ≠ 구현자 검사용).
- (T21) 규칙 파일: Claude가 실제로 읽는 파일만 — `CLAUDE.md`(어디든)·`.claude/`, 그리고 origin/main의 `CLAUDE.md`·`.claude/CLAUDE.md`가 `@경로`로 불러오는 파일(5단계까지, 코드 블록·홈·절대 경로 제외, `rule_files`). 이름이 `AGENTS.md`라는 것만으로는 규칙 파일이 아니다(매니저 레포·trova-app의 `AGENTS.md`는 불러오므로 🔴, trova-frontend의 `AGENTS.md`는 문서). PR에서 `CLAUDE.md`를 바꿔도 불러오기 목록은 main 기준. 실행 중 읽는 리소스(`runtime_text_paths`: `src/<…>/resources/`·`src/main/assets/`·`res/raw/`) 아래의 `.txt`·`.md`는 코드. 고정 🔴에 `am/state.py` 추가, `scripts/check_approvals.py`는 민감. `REVIEW_VERSION` 5.
  (T22) 불러오기 시작점은 main의 모든 `CLAUDE.md`(하위 폴더 포함, `**/CLAUDE.md`)와 `rule_entry_files`. 규칙 파일이 심볼릭 링크(git 모드 120000)면 링크 대상(과 그 안의 불러오기 — 기준 폴더는 링크 위치·대상 위치 둘 다)도 규칙 파일, 레포 밖·절대 경로·`..` 탈출 링크는 따라가지 않는다. 불러오기 경로는 git의 실제 경로로 맞추고(대소문자만 다르면 실제 경로, 맥·윈도우의 Claude는 읽으므로) 비교는 git 경로로 대소문자를 구분한다. `REVIEW_VERSION` 6.
  (T23) 규칙 폴더 이름과 같은 경로 자체(`.claude` 링크를 바꾸거나 새로 만드는 PR — 링크든 아니든 그 이름의 경로)도 규칙 파일. 불러오기를 거쳐 간 중간 폴더 링크는 링크 경로(`shared`)와 링크 쪽 경로(`shared/rules.md`, main에 없으므로 missing)를 실제 경로와 함께 규칙 목록에 넣는다. 진입 파일이 폴더 링크로 풀려도(`.claude/CLAUDE.md` → `tools/agent/CLAUDE.md`) 불러오기 기준 폴더는 링크 위치·실제 위치 둘 다. `REVIEW_VERSION` 7, 공통 기본값 `version` 6.
- (T23, 4단계 준비) 점수 계산은 두 파일로 나뉜다:

  | 파일 | 하는 일 |
  |---|---|
  | `am/review_core.py` (순수) | 분류·점수·등급·규칙 파일 판정(`rule_sets_from(tree, read, cfg)` — 기준 ref의 트리와 읽기 함수만 받음)·레포 설정 병합(`parse_settings`·`extra_for`)·판정 표 댓글(`markdown`). state·gh·가드 위치에 기대지 않는다. 맨 아래 '단독 실행부'(`standalone`)는 복사본의 진입점 — 매니저에서는 쓰지 않는다. 첫 줄이 `REVIEW_VERSION`. 고정 🔴 |
  | `am/review.py` | git·gh·가드 위치로 입력을 모아 core를 부른다(`score`, `calibrate`), review.json 판정, 복사본 내보내기(`export_text`)·버전 확인(`copy_status`), Actions 라벨 읽기(`pr_risk_label`) |

  `am review export <경로>` → 서비스 레포 복사본 `.github/review/review_risk.py` = 첫 줄 `# review_risk version=<REVIEW_VERSION> sha256=<첫 줄을 뺀 본문 해시>` + 안내 + `review_core.py`(`DEFAULT_CONFIG`에 공통 기본값 `config/review.json`, 키 정렬) + 실행 줄. 같은 코드·설정이면 같은 바이트. 복사본은 `--base <sha> --head <sha> [--json] [--markdown] [--repo owner/name]`으로 `base...head`를 점수로 내고, 규칙 파일·`.github/review-risk.json`은 base에서 읽는다(매니저가 origin/main에서 읽는 것과 같은 순서 — `score_tree`).
  `am review copy-check <slug>`: 그 레포 origin/main의 복사본 첫 줄이 지금 export와 같은지(같음 / 다름 / 없음 / 모름, 다름·모름이면 종료 코드 1). 본문이 첫 줄 해시와 다르면(손으로 고침) 다름. '없음'은 origin/main을 읽었고 그 경로가 트리에 없을 때만이고, 로컬 레포가 없거나 git이 실패하면 '모름'(`copy_status`의 `unknown`, T23 수정 2 — 읽기 실패를 통과시키지 않음).
  `review_verdict.manager_grade`·`actions_grade`(T23): PR 번호가 있으면 `am review score`/`record`가 PR의 `risk:low|medium|high` 라벨(gh)을 읽어 매니저 위험 등급과 비교해 높은 쪽을 위험 등급(`grade`)으로 쓴다(점수 숫자는 매니저 계산). 라벨이 없거나 읽지 못하면 매니저 값만, 경고 한 줄.
  설치 묶음은 `kit/service-review/`(워크플로·PR 템플릿·REVIEW.md 틀·CODEOWNERS 틀·설치 안내). 워크플로는 PR 체크아웃의 코드를 실행하지 않는다 — base 커밋에서 꺼낸 복사본만 `python3 -I`로 `$RUNNER_TEMP`에서(git은 `GIT_DIR`), 라벨은 `jq`로 읽고, base에 복사본이 없으면 계산하지 않고 `risk:high`. 판정 표 댓글의 이유 칸은 코드 글자로 감싸 PR이 정한 경로가 `@멘션`·마크다운이 되지 않게 한다.
- 자동 병합: `merge_auto_ok(p, ref, root, head, merge)` 하나로 판단한다(`allow_gate`·`done` 검사·가드의 `gh pr merge`/`pulls/<n>/merge`·`am approve`의 auto 판정).
  `merge_main`이 사용자 `auto_gates`에 있고, 그 PR 작업이 검증 통과이고, 판정이 검증 판정(`source: "review"`, T21 — `risk-only`는 🟢여도 사람)이고 이 PR 번호·이 버전으로 매겨졌고 🟢(사용자 `merge_auto`에 `"orange"`가 있으면 🟠도)이고, 판정 뒤 작업 브랜치 head(로컬·원격 추적)가 그대로일 때만 자동.
  T23: 점수 복사본이 있는 레포는 로컬 origin/main의 복사본이 지금 export와 같아야 한다 — 다르면 사람("점수 복사본 버전 다름 — 맞추는 PR 먼저"). 복사본이 아직 없는 레포는 지금처럼. 읽지 못하면(모름) 사람.
  실제 병합 명령(`merge=True`)은 판정 head를 고정해야 한다: `gh pr merge <n> --match-head-commit <head_sha>`, API는 본문 `sha`. 🔴·판정 없음·head 바뀜·고정 없음 → 사람. 자동 병합 기록에는 판정 head를 남겨, 병합 뒤 브랜치를 지워도 `done` 검사가 같은 판정임을 안다.
  사람 승인(`am approve merge_main --ref PR#n`)에도 그때의 판정 `head`를 남기고, 판정 head·브랜치 head가 바뀌면 그 승인은 쓰지 않는다(`has_approval`).
  (T20) 검증 head는 검증자가 실제로 본 커밋(`am task verify … --head <40자리>`)만 — 기록 순간 작업 브랜치를 가져와 GitHub head와 다르면 거절, `--head`가 없으면 검증은 기록되지만 자동 병합에는 못 쓴다.
  (T20) 병합 명령 줄에 셸 확장 문자(`{`·`}`·`*`·`?`·`[`·`~`·`$`·백틱)가 있으면 자동 병합하지 않는다(원래 줄 기준). PR 번호는 옵션 값(`--subject 4`)을 건너뛴 위치 인수에서만(`_pr_merge_parse` — 사람 승인 ref와 같은 함수).
  (T20) main을 바꿀 수 있는데 판정 head 고정을 확인할 수 없는 경로는 모두 사람(merge_main, PR 없음): main을 가리키는 모든 refspec(`x:main`·`x:heads/main`·`x:refs/heads/main`), main에서 refspec 없는 push(`--tags`만은 예외), graphql `mergePullRequest`·`mergeBranch`·`createCommitOnBranch`·`updateRef(s)`·`enablePullRequestAutoMerge`·`enqueuePullRequest`(T21)·본문을 볼 수 없는 요청·GHES 주소(`https://<호스트>/api/graphql`)나 `--hostname`의 모든 mutation(T21), `PUT`/`DELETE repos/…/contents/…`(branch가 main이거나 없을 때), `merge-upstream`, 쿼리 문자열·절대 URL을 붙인 `merges`·`git/refs/heads/main`. `pulls/<n>/merge`도 절대 URL·쿼리 문자열·`--hostname`이면 사람.
- 관찰 기간: 판정 뒤 병합된 PR 중 코드가 바뀐 것(kind가 docs가 아님)을 모든 프로젝트 합산으로 센다(`config/review.json`의 `observation_count`, 기본 10). `am status`에 "관찰 기간 n/10", 다 차면 "관찰 기간 끝 — am review log로 보고, 🟠 자동 병합 여부 제안".
- (T25 5단계 LEARN, 2026-12-11) `tasks[].learn[]`: `am review learn <slug> <작업>`이 판정에서 만든 배울 것 제안
  `{n, trigger(red|rejected|flag|fixed), at, head_sha, pr, incident{date, pr, what, learned}, rule{id, text, why, evidence[{severity, lens, location, summary}]}|null, status(proposed|approved|dropped|applied), changes[{status, at, note, ref}], ref?}`.
  계기는 `review.learn_triggers`(red = 검증 내용 🔴, rejected = `review_rejections` 있음, flag = `review_flags` 있음, fixed = 수정 루프 1 이상이고 done — 다른 계기가 없을 때만), 없으면 기록하지 않는다. `rule`은 red·rejected·flag일 때만 — 번호는 로컬 레포 `origin/main:REVIEW.md` 규칙 표의 최대 R + 1(반영 전 제안 번호 포함, 못 읽으면 `R-??`).
  같은 head·같은 계기는 한 번만(`state.find_learn`, 멱등). 상태는 `am review learn-set`으로만: proposed → approved|dropped(note 필수), approved → applied(ref 필수)|dropped, applied·dropped는 끝(`state.LEARN_NEXT`).
  `tasks[].review_rejections[{note, at, head_sha, pr}]`: 사용자가 병합을 반려함(`am review learn --rejected --note`, 같은 head·같은 답은 한 번). `am review log`는 '배울 것' 칸(`state.learn_label`)과 🔴 비율 줄(목표 10~25%), `am status`는 제안 대기·반영 PR 필요 건수를 보인다.
- requests: 가드가 막은 승인 요청 `{gate, ref, cmd, impact, risk}` — 승인이 기록되면 대기 목록에서 빠진다(`am report`).
- `am status <slug>`의 "다음:" 줄이 이어하기 힌트.

## 5. 역할·신뢰 계층·실행 시점 강제 (2026-11-09 추가)
- 역할 4계층: 매니저(조율·승인 요청) → 코디네이터(Orca orchestration) → 작업 에이전트(Claude Code·Codex, 역할 고정 없음) → 검증 에이전트(구현 모델의 반대쪽). 세부는 AGENTS.md.
- 신뢰 계층: ① 구조·규칙 ② Lint·Test·CI ③ AGENTS.md·CLAUDE.md 지침(reviewflow) ④ 중요한 변경만 사용자.
- **`am guard`** (`am/guard.py`): Claude Code·Codex PreToolUse 훅이 도구 실행 **전에** 부른다. 훅은 레포의 `.claude/settings.json`(커밋됨 → 모든 워크트리에 적용)에 있고, 가드 위치는 기기마다 `~/.config/agent-manager/home`(`am setup`).

```
도구 호출 ─▶ 금지? ──예──▶ 차단 (승인으로도 불가)
              │아니오
              ▼
          am approve? ──예──▶ Claude: 사용자 확인 창 / Codex: 차단(사용자가 직접)
              │아니오
              ▼
          승인 필요 명령? ──아니오──▶ opaque 정책 검사 → 허용 또는 확인
              │예
              ▼
          cwd → git common dir → 프로젝트 → project.json에 gate(+ref) 승인? ──예──▶ opaque 정책 검사 + 기록
              │아니오
              ▼
          차단 + 승인 요청(명령·영향 범위·위험) 기록 → 매니저가 사용자에게 보여 줌
```
- 아래의 확인 설명 중 opaque(해석 불가) 판정은 최종적으로 “기본 허용 + 기록” 정책과 설정을 따른다. 금지·승인 필요·승인 기록 명령의 처리는 유지한다.
- 명령은 `&& ; | 줄바꿈` 단위로 나눠 하나씩 본다. `rm -rf node_modules` 같은 빌드 산출물·임시 폴더 삭제는 자동 진행.
- ref 단위 승인: `push`는 브랜치, `merge_main`은 `PR#n`, ref 없는 승인은 그 gate 전체.
- 훅은 `python3`의 Python 3.10 이상 실행 성공을 표준입력 없이 확인하고 실패하면 `python`을 쓴다. 위치 파일은 있지만 둘 다 실행되지 않으면 종료 코드 2로 차단한다. `am setup --install`은 오래된 훅을 제자리에서 갱신하며, `am doctor`는 격리된 위치 파일과 무해한 가드로 훅 실행을 점검한다.
- 원격 업로드(scp·rsync·sftp), SSH의 서버 변경·대화형 접속·불명확한 실행, 셸을 통한 `deploy.sh` 실행은 각각 서버·스크립트별 배포 승인 대상이다(`--dry-run`·`--checks-only` 단독은 사람 확인). 로컬 접속 프로그램·설정을 바꾸는 옵션은 배포 승인과 별도로 사람 확인이 필요하다. SSH 읽기 명령과 다운로드는 기본 사람 확인을 유지한다.
  - 배포 스크립트 승인 대상은 `repo-script:<레포 기준 상대 경로>`(예: `repo-script:scripts/deploy.sh`) — 서버 별칭(`deploy.sh`라는 SSH 서버)과 겹치지 않는다. Claude Code 플러그인에 들어 있는 스크립트(`~/.claude/plugins/cache/<마켓>/<플러그인>/<버전>/…`, `marketplaces/<마켓>/plugins/<플러그인>/…`)는 버전을 뺀 `plugin-script:<마켓>/<플러그인>/<경로>`(예: devflow의 `plugin-script:taeng-marketplace/devflow/scripts/deploy.sh`). 두 이름공간은 최상위에서 나뉘고, 경로에 콜론(`:`)이 있으면 승인 대상을 만들지 않는다 — 레포 안 `./plugin-script:…/deploy.sh` 같은 폴더 이름으로 다른 승인을 흉내 낼 수 없다. 그 밖의 레포 밖이나 PATH에서 찾는 `deploy.sh`, 콜론이 든 경로는 사람 확인 + 대상 없는(전체) 배포 승인이 필요하다.
  - **접속 프로그램 옵션은 허용 목록**(`TRANSPORT_SAFE`): ssh `-q -v -t -T -C -4 -6 -n -x -i -p -l -o`, scp·sftp는 여기에 `-r -p -P -c`(scp `-B -O -T`), rsync는 `-a -v -z -r …`·`--delete`·`--exclude`·`--progress` 같은 전송 옵션과 `-e "ssh <허용 옵션>"`(서버·명령 같은 피연산자나 `--`가 들어 있으면 rsync가 붙이는 승인된 서버 대신 그 서버·명령이 쓰이므로 사람 확인). `-o`는 BatchMode·StrictHostKeyChecking·ConnectTimeout·ServerAlive*·Port·User·IdentityFile 등 접속 설정만, `UserKnownHostsFile`은 `/dev/null`일 때만(Windows에서는 `NUL`도 — 다른 OS에서 `nul`은 보통 파일). 목록 밖 옵션(`-I` PKCS#11 라이브러리, `-A`, `-S`, `-F`, `-P` 태그, `--rsync-path` …)은 배포 승인과 별도로 사람 확인. 로컬 파일에 쓰는 옵션(ssh `-E`, rsync `--log-file`·`--write-batch`·`--only-write-batch`, `-e "ssh -E …"` 포함)은 그 경로를 파일 쓰기 검사에 넘긴다 — 상태 파일이면 금지.
  - **셸 옵션도 허용 목록**(bash·sh·zsh·dash): `-c -e -u -x -v -n -f -E -l`, `-o pipefail|errexit|nounset|xtrace|verbose|noglob|noclobber|errtrace`, `--norc --noprofile --posix --login`. `-l`은 Codex가 모든 명령을 `bash -lc`로 감싸기 때문에 허용한다(사용자 기본 프로필, 명령에 적힌 파일이 아님). 목록 밖(`--rcfile`·`--init-file`·`-i`·`-s`·`-O` …)은 초기화 파일·다른 입력을 실행할 수 있어 사람 확인. `ENV=`·`BASH_ENV=`·`ZDOTDIR=` 같은 접두는 기존 환경 변수 접두 규칙으로 사람 확인.
  - 셸의 `-c`(`-xc`·`-ec`·`--norc -c`·`-o pipefail -c` 포함)는 첫 비옵션 인수(스크립트) **앞**에 있을 때만 명령 문자열 플래그로 본다. `bash deploy.sh -c true`의 `-c`는 스크립트 인수이고, `--` 뒤의 `-c`는 스크립트 이름이다. PowerShell·cmd도 같은 규칙(`pwsh x.ps1 -c ...` → 스크립트 실행).
  - `h:/opt/`처럼 한 글자 서버는 Windows가 아닐 때 서버로 본다(Windows에서는 드라이브 문자 — 로컬 경로).
  - SSH 원격 문자열의 curl은 묶음 옵션(`-sSLX POST`)과 서버에 파일을 쓰는 옵션(`-c`·`-D`·`--trace` 등)도 변경으로 보아 배포 승인 대상이다.
  - 알려진 보수적 판정(안전 쪽, 고치지 않음): 원격 문자열 안 작은따옴표 묶음과 백틱이 섞이면 따옴표 경계를 확정하지 않고 읽기 전용으로 인정하지 않는다 — 그 명령은 배포 승인 또는 사람 확인으로 간다.
- 입력이 비었거나 깨지거나 가드 자체가 오류 나면 종료 코드 2로 막는다(fail closed). 기기에 `am setup`이 안 돼 있으면 훅은 아무것도 하지 않는다 — `am doctor`·세션 시작 규칙으로 확인.
- CI(`.github/workflows/test.yml`): 테스트를 Ubuntu·Windows에서, 그리고 `project.json`의 기존 승인 기록이 바뀌거나 지워지면 실패(append-only, `scripts/check_approvals.py`).
- **가드는 명령을 해석한다**(정규식으로 문자열 전체를 훑지 않음):
  - 따옴표 밖에서만 `; | & { } ( )`·줄바꿈으로 나누고, `$(...)`·`` `...` `` 안의 명령도 따로 검사한다.
  - escape(bash `\`, PowerShell `` ` ``, cmd `^`)는 미리 풀지 않고 "효력 없는 글자"로 남긴 채 나눈다 — `echo \"; git push`의 `\"`가 따옴표를 열어 뒤 명령을 숨기지 못한다. cmd에는 작은따옴표가 없다는 것도 반영한다.
  - `bash -c`·`powershell -Command`·`cmd /c`·`env`·`&`·`sudo`·`npx`/`pnpm dlx`/`npm exec`, 그리고 `timeout`·`nice`·`nohup`·`stdbuf`·`setsid`·`ionice`·`chronic`·`exec`·`command`·`watch`(→ `sh -c`)를 벗겨 안쪽 명령을 그대로 분석한다. `xargs`와 `find -exec/-execdir/-ok`의 안쪽 명령도 분석하되, 미리 모르는 인수(파일 이름)로 실행되므로 읽기 명령만 자동 허용한다. `find -delete`는 삭제 승인.
  - **기본 허용 + 기록**(사용자 지시 2026-11-18): 해석을 끝내지 못한 명령(opaque)도 금지·미승인 작업·승인 기록 명령이 아니고, 해당 구간에 아래 위험 신호가 없으면 확인 창 없이 실행한다. 변수 값은 읽지 않고 보이는 글자만 검사한다. 다만 실행할 명령 자체가 변수·치환으로 정해지거나 셸이 표준입력을 실행하거나 코드 안에서 명령을 조합·호출하면 위험 단어가 없어도 확인한다. 알려진 안전 명령의 커밋 메시지·문서 인수까지 위험 명령으로 취급하지 않는다.
  - 위험 신호는 `OPAQUE_RISK_SIGNALS` 상수와 테스트로 고정한다: `git push`, `gh pr merge`, `gh repo`, `gh release`, `gh api` 쓰기 메서드·필드; `ssh/scp/rsync/sftp`; `deploy`; `sudo/systemctl/service`; `rm -r/-rf`, `find -delete`, `shred`; `kill/pkill`; `docker/kubectl/terraform/helm`; `psql/mysql/mongo/redis-cli/supabase`, `DROP/DELETE FROM/TRUNCATE/ALTER`; `curl/wget/http`의 POST·PUT·PATCH·DELETE·데이터 전송; `npm/pnpm/yarn publish`; `eas submit/update`; base64 디코드·eval·source·다운로드한 코드의 셸 실행; `.env`, `*.pem`, `id_rsa`, `credentials` 비밀값 파일. 기존 보호 단어 목록 `TRIPWIRES` 전체도 opaque 구간에 적용한다. 승인 조작(`approve`), 인증값 출력(`auth token`), `merge`, `no-verify`, 배포 서비스(`vercel/netlify/flyctl/firebase deploy`), `project.json`·`.am/` 등도 확인 대상으로 남긴다. 위험 신호가 보이면 Claude 확인 창·Codex 차단을 유지한다.
  - 기본(allow) 모드의 자동 허용은 **허용 목록 방식**이다: opaque 판정마다 사유 코드를 붙이고, 위험이 낮다고 명시한 코드(`LOW_RISK_CODES`: `unknown_program` PATH의 모르는 프로그램, `unlisted_build` 허용 목록 밖 npm·gradlew 등 테스트·빌드, `variable_args` 명령 인수의 변수, `outside_cd` 작업 트리 밖 폴더 이동 — 뒤 명령이 모두 읽기일 때만, `clean_script` 원격 main과 같은 스크립트 실행 — 같은 레포에 그 언어 소스의 수정·미추적 파일이 하나도 없을 때만)만 위험 신호가 없을 때 확인 없이 허용한다. 코드가 없는 opaque(같은 명령줄 바꿔치기로 인한 신뢰 끊기, 코드 실행, 실행 옵션, 쓰기 경로 불명, 경로로 부른 로컬 실행 파일 등)는 기본 모드에서도 확인이다. 래퍼(`uv run`, `pnpm/npm/yarn exec`, `npx`, `bunx`, `busybox`, `env`, `nice`, `timeout`, `xargs` 등)나 버전 붙은 이름(`php8.3`, `python3.12`, `node22`) 뒤라도 인터프리터·셸 이름 다음에 코드 옵션이 보이면 코드 실행으로 확인한다. `DefaultModeShadowTest`가 T6·T7·빌드 허용 목록 검사를 다시 돌리며 기본 모드에서만 허용으로 바뀐 판정이 이 코드뿐인지 고정한다.
  - `config/guard.json`의 `{"opaque":"allow"}`가 기본이며 파일이 없어도 같다. `{"opaque":"ask"}`면 예전처럼 모든 opaque 명령을 확인한다. 설정이 깨지거나 읽히지 않으면 확인 방식으로 돌아간다. Write/Edit 같은 파일 도구의 기존 경로 판정은 유지한다. 설정을 에이전트가 바꿔 보호를 끄지 못하도록 `config/guard.json` 수정·삭제·덮어쓰기는 금지하며, 사용자가 직접 수정해야 한다.
  - 자동 허용한 opaque 명령은 프로젝트 이력에 `확인 없이 실행: <사유>; 명령: <요약>`으로 남긴다. 프로젝트를 찾지 못하거나, Orca 작업 폴더이거나, 등록된 원래 레포 경로가 아니라 origin 주소로만 찾은 경우에는 `~/.config/agent-manager/guard-allowed.log`에 한 줄로 덧붙인다(여러 작업자가 상태 파일을 동시에 고쳐 쓰지 않게). 명령은 비밀번호 키와 옵션(`MYSQL_PWD`, `--pass`, `-p값` 포함), URL 사용자정보, 알려진 토큰 접두, Authorization 헤더 등 비밀값처럼 보이는 토큰을 가린 뒤 120자로 자르고 줄바꿈을 없앤다. 기록 실패는 실행을 막지 않는다.
  - git 앞 옵션(`-C <폴더>`는 그 폴더 기준), git 별칭(실제 내용으로 펼침, `!셸` 별칭은 사람 확인), gh `-R/--repo`(이 프로젝트 저장소와 다르면 금지), python 옵션(`-u -m am approve`)을 해석한다.
  - 해석이 끝난 명령은 명령어 자리를 보므로 커밋 메시지·echo 인수 속 글자는 무시한다. opaque 구간의 위험 신호 검사는 인수의 글자도 본다.
  - 변수·인코딩된 명령·짝 없는 치환·스크립트 안 subprocess도 opaque 정책을 따른다. eval 등 위험 신호가 보이거나 `ask` 설정일 때 사람에게 넘긴다(Claude 확인 창, Codex 차단).
- **위협 모델**: 가드는 협조적인 에이전트의 실수를 막는 장치다. 인터프리터 밖에서 문자열을 일부러 쪼개 위험 단어를 숨기는 적대적 우회(`"git pu""sh"`, `"git pu"."sh"`)까지 글자 검사로 막지는 못하며, 그런 경우는 뒤에 있는 Claude Code 자체 권한 검사에 맡긴다. 대신 코드 실행 지점은 내용과 상관없이 확인한다(Claude 확인 창, Codex 차단). 인터프리터(python·node·deno·bun·ruby·perl·php·lua·osascript·pwsh·tclsh·Rscript·awk 등)는 버전 확인·허용 목록의 테스트 명령·이 매니저의 `python -m am`, 또는 '작업 폴더 안 원격 main과 같은 스크립트 파일 하나 실행'으로 판명될 때만 기존 판정을 받고, 그 밖(옵션·heredoc·파일 인수 없음·파이프 입력·수정·미추적 스크립트)은 모두 확인이다. 명령 실행 옵션(`rg --pre`, `git grep -O`, `man -P`, `less +!`, `tar --to-command`·`-I`, `find -exec`·`xargs`의 쓰기 명령)도 확인이다. 그 밖의 예: 인터프리터 코드 문자열(`python -c`, `node`/`bun -e`, `ruby`/`perl -e`, `php -r`, `lua -e`, `osascript -e`, `Rscript -e`, `deno eval`, `pwsh`/`powershell -c`·`-EncodedCommand`), 셸·인터프리터가 표준입력·`/dev/stdin`에서 읽는 프로그램(`… | bash`, `… | python3 -`, `… | tclsh`), `eval`·`source`, 명령 실행 옵션(GNU `sed`의 `e` 명령·`s///e`, `awk`의 `system`·파이프, `git -c alias.*`·허용 목록 밖 `git -c` 설정, `git config alias.*`, `rebase --exec`, `submodule foreach`, `bisect run`). 감사 기록 마스킹은 `-p 값`, `-u`/`--user 사용자:비밀번호`(붙여 쓰기·따옴표 포함), Cookie 헤더·`curl -b` 값 전체, 이름에 PASS·PWD·SECRET·TOKEN·KEY·DSN·COOKIE·AUTH가 든 키=값, `glpat-`·`AIza` 키까지 가린다.
- **한계(남는 위험) — 정직하게**: 가드는 안전벨트지 샌드박스가 아니다. 아래의 “사람 확인”·“자동 허용하지 않음”은 파서가 opaque로 분류한다는 뜻이다. 최종 실행은 위의 2026-11-18 정책을 따른다. 실행 내용을 미리 다 알 수 없는 수정된 스크립트는 위험 신호가 보이지 않으면 기본 설정에서 실행될 수 있다. 확인 대상으로 인식하지 못한 동적 코드 문법도 남을 수 있다. 글자 검사로 숨겨진 실행을 증명할 수 없고, 로그 마스킹도 모든 비밀값을 알아내지는 못한다.
  - 테스트·빌드는 좁은 명령 목록으로 허용한다: `gradlew[.bat]`의 `test/build/check/compileJava/compileTestJava/classes/testClasses/assemble` 및 제한된 옵션, 트리 안 경로의 `-p`; `npm ci`·`npm install`(인수 없음), package.json scripts에 있는 `npm test`·`npm run[-script] build/test/lint`, `npx vitest run`; 작업 트리 안 경로·점 이름만 받는 `python -m unittest`(작업 폴더에 `unittest.py`·`unittest/`가 있으면 `python -I -m unittest`만), 추적된 `.py`·`.sh`의 `python`·`sh` 실행, 이 매니저 레포 자신의 `python -m am`이다. 파일 실행은 기준(`refs/remotes/origin/main`)과 인덱스·실제 파일 내용이 모두 같아야 하고(CRLF/LF 차이는 허용, 경로 여러 개를 `ls-files -v`·`cat-file --batch` 두 번으로 묶어 본다), `python` 스크립트는 같은 폴더의 `.py`도 모두 기준과 같고 추적 안 된 `.py`가 없어야 한다(모듈 shadowing). assume-unchanged·skip-worktree·심볼릭 링크는 허용하지 않는다.
  - 기준은 **믿을 수 있을 때만** 쓴다: origin이 네트워크 주소(insteadOf 적용 후)이고, 그 ref의 마지막 reflog가 fetch·pull·clone·push가 남긴 것이며 현재 값과 같아야 한다. `git replace`는 무시하고 읽는다. 아니면 사람 확인. 같은 세션에서 기준을 바꿀 수 있는 명령(`update-ref`·`replace`·`symbolic-ref` 쓰기, `fetch`/`pull`의 `:` refspec·경로/URL 원격, `remote add/set-url/…`, `remote.*`·`url.*` 설정, `git -c remote.…/url.…`, `push .`·`refs/remotes/`로의 push)과 `.git/` 안 파일 쓰기도 사람 확인이다. 자동 fetch는 하지 않는다. 남는 한계: 사람이 승인한 위 명령(`update-ref -m "fetch …"`)이나 가드 밖 프로그램이 reflog까지 맞춰 위조하면 막지 못한다.
  - Gradle은 wrapper·build/settings.gradle(.kts)·gradle.properties·init.d·buildSrc·build-logic(트리 전체, 무시된 파일 포함, 무시된 폴더는 접어서 본다), npm/npx는 현재 폴더와 그 위 폴더들의 package.json·package-lock.json·npm-shrinkwrap.json·.npmrc(무시된 파일 포함, workspaces가 있으면 트리 전체)의 추가·삭제·수정을 같은 기준으로 검사한다. 기준 ref·reflog는 `.git` 파일에서 직접 읽고(reftable 저장소면 기준 없음 → 사람 확인), 한 판정 안의 git 조회는 캐시한다 — `npm test` 판정은 git 프로세스 3개, `npm -v` 같은 읽기 명령은 0개. 브랜치가 이 파일들을 정당하게 바꿔도(의존성 추가) 기준에 들어가기 전까지는 사람 확인이다.
  - 환경: 명령 앞 `X=1`, `env X=1`, 그리고 **같은 명령줄에서 환경을 바꾸는 것**(`export`·`declare`·`typeset`·`readonly`·`local`·`unset`·`setx`·`shopt`·`alias`, `set -a`/`allexport`/cmd `set X=1`, `.`·`source`, PowerShell `$env:`·`Set-Item env:`)이 있으면 자동 허용하지 않는다(위험 변수 목록이 아니라 "바꾸면 사람 확인"). 기준과 같은 package.json 스크립트 본문의 접두(`NODE_ENV=test jest`)만 예외. `export`·`declare -x`처럼 값을 출력만 하는 형태는 인증정보 노출로 금지.
  - npm: 앞 옵션(`--prefix`·`-w` 등)과 별칭(`t`, `rum`, `urn`, `x`, `i`…)을 풀어 실행 이름을 정하고, deploy/release/publish/push면 배포 승인을 요구한다. 스크립트와 pre/post(`ci`·`install`이면 install·prepare 계열) 본문의 승인 대상 명령도 승인을 요구한다. 읽기만 하는 `ls`·`view`·`audit`(fix 제외)·`-v` 등은 허용, `npm install <패키지>`·옵션 붙은 실행·`pnpm`·`yarn`·`bun` 실행·`npx`/`pnpx`/`bunx`/`npm x`/`pnpm dlx`/`yarn dlx`/`bun x`는 사람 확인.
  - heredoc: 머리줄을 일반 명령처럼 `; && | &`로 나눠 하나씩 판정한다. 본문을 프로그램으로 검사해 자동 허용하는 건 `python`·`py -3`·`node`에 인수가 없거나 `-`만 있는 단일 명령뿐이다(버전·`pythonw` 같은 이름 포함). 단일 일반 명령(`cat`·`tee`·gh·Orca 등 기존 KNOWN 목록)의 본문은 데이터로 보고, 머리줄의 쓰기·승인·금지는 그대로 검사한다. Git은 `commit/notes/tag`의 `-F -`·`--file -`·`--file=-` 메시지 입력만 데이터로 본다. 따라서 커밋 메시지·위임 문서 속 배포 예시는 실행으로 오인하지 않는다. 셸·인터프리터·SSH·실행 래퍼·알 수 없는 명령이나 복합 머리줄은 기존 사람 확인과 본문 검사를 유지한다. 종료 태그는 정확히 일치해야 하며, `<<-`·`<<<`·인용 안 한 본문의 `$(…)`는 사람 확인이다. Python AST 경로 검사와 불명확한 쓰기의 상태 파일 문자열 안전망을 함께 적용한다. 동적 import·exec/eval·알 수 없는 함수·제어 흐름은 자동 허용하지 않는다.
  - 폴더 이동은 `if`·`!`·`time`·`command`·`builtin` 뒤와 괄호·중괄호 안의 `cd`·`pushd`·`chdir`·`Set-Location`까지 보고, 작업 트리 안의 존재하는 폴더로 가는 `cd`만 따라간다(그 밖은 사람 확인). Windows에서는 Git Bash의 `/c/...`도 실제 드라이브 경로로 검사한다. 네이티브 `/c` 폴더가 따로 존재해 해석이 모호하면 사람 확인이다. 심볼릭 링크·junction의 실제 경로도 작업 트리 안이어야 한다.
  - 읽기 조합은 별도 우회 허용 없이 각 조각을 기존 검사로 판정한다. `cat/ls/grep/head/tail/wc/sort/uniq/find`와 Git 읽기를 `;`, `&&`, `||`, 파이프로 연결하거나 `2>/dev/null`로 오류 출력을 버려도 모든 조각이 통과하면 자동 허용이다. 읽기 도구의 파일 출력(`cat > x`, `sort -o`, `uniq INPUT OUTPUT`)과 조합 안 `find -exec/-execdir/-ok/-okdir/-delete/-fprint/-fprint0/-fprintf/-fls`는 사람 확인 이상이다. 상태 파일·인증정보·승인 대상 명령은 기존 금지·승인 판정을 유지한다. 문서용 heredoc 쓰기와 단독 `find -exec`의 기존 읽기 전용 규칙은 유지한다.
  - `git apply/am`의 heredoc과 패치 파일은 같은 `_patch_paths` 검사로 생성·수정·삭제·이름 변경의 양쪽 경로를 검사한다. `-p`·`--directory`·`git -C`를 반영한 실제 위치를 원래 작업 폴더 기준으로 검사하므로 상태 파일과 다른 프로젝트 수정은 계속 금지하며, 경로 이스케이프·미지원 옵션·읽을 수 없는 입력은 사람 확인이다. `git am`은 전체 메일 묶음에서 7bit/8bit 이외의 Content-Transfer-Encoding, multipart 또는 연속된 base64 모양 본문을 발견하면 사람 확인으로 돌린다. heredoc과 파일 입력에 같은 검사를 적용하며, 전송 인코딩을 해석하지 않고 경로를 신뢰하는 우회를 막기 위해 긴 영숫자 본문도 보수적으로 확인할 수 있다.
  - 작업 트리 밖으로 `cd`해도 존재하는 절대·홈 경로이고 이후가 읽기 목록·제한된 Git 조회·`orca orchestration check/worker-show`뿐이면 허용한다. 이동한 폴더에서 각 명령의 옵션·출력·인증정보를 다시 검사하므로 쓰기·업로드·배포·삭제가 섞이면 예외가 적용되지 않는다. 상대 경로로 트리 밖 이동·변수·명령 치환·없는 경로는 계속 사람 확인이다.
  - 추적된 검사 스크립트는 기존 원격 기준·인덱스·파일·Python 형제 모듈 검사를 유지하며 `bash/zsh/dash`의 `.sh` 실행과 명시적 경로(`./scripts/check.py` 등) 실행도 같은 기준을 적용한다. 새 파일·로컬 커밋만 된 파일·변경 파일·추적되지 않은 형제 모듈은 계속 사람 확인이며 T6의 `deploy.sh` 판정이 먼저 적용된다.
  - 설치된 `taeng-marketplace/reviewflow/scripts/review.sh collect [대상]`는 검토한 0.1.0 파일의 SHA-256과 일치할 때만 허용한다. 플러그인 설치 경로·내부 심볼릭 링크·단일 숫자/브랜치 인수를 검사하며, 내용 변경·다른 작업(`record/comment`)·추가 인수는 사람 확인이다. 이 버전은 origin에서 자료를 가져오고 로컬 보고서/사용 로그를 쓰므로 완전한 읽기 전용은 아니며, 버전 갱신은 다시 검토해야 한다.
  - `.am`의 실제 설정은 `am/state.py`가 읽는 `.am/local.json`, 승인·상태는 `projects/<slug>/project.json`이다. 현재 작업 트리의 `.am/specs/` 하위 지시문·재현 파일만 직접 쓰기를 허용하고, 디렉터리 자체·상태 파일 이름·중첩 `.am/.git`·상위 경로 탈출·설정 폴더를 바꾸는 심볼릭 링크는 보호한다. macOS의 `/private/tmp/claude-*/…/scratchpad/`도 실제 경로 기준 임시 문서 쓰기를 허용하되 다른 프로젝트와 상태 파일 보호는 먼저 적용한다.
  - Gradle 출력·테스트 옵션은 `--console=plain|rich|auto`, `--info`, `--quiet/-q`, `--stacktrace`, `--warning-mode=값`, `--tests 패턴`, `--rerun/--rerun-tasks`, `--no-daemon`, `--offline`을 허용한다. `--tests`는 비어 있거나 옵션으로 시작하는 값을 받지 않는다. `cd backend; ./gradlew.bat test --console=plain`과 `npm test -- src/unit.test.ts -t "테스트 이름"`도 빌드 입력·스크립트가 기준과 같아야 허용한다. 출력 옵션으로 입력 파일 검사를 생략하지 않는다.
  - 이 검사는 코드 실행의 안전성을 증명하지 않는다. 기준 브랜치 자체의 악성 코드, 테스트 러너가 읽는 수정된 테스트·cwd의 모듈 shadowing(`python -m unittest`), build 설정에서 불러오는 외부 파일·플러그인, 이미 상속된 환경 변수·사용자 홈 설정·설치된 의존성·npm lifecycle의 간접 실행, 검사 후 실행 전 변경은 완전하게 검사하지 못한다. 허용된 테스트·빌드 역시 임의 코드를 실행할 수 있으므로 격리와 교차 검증이 필요하다.
  - Git 읽기 명령은 하위 명령별 옵션 허용 목록을 적용한다. `--upload-pack`·`--exec`·`--ext-diff`·`--textconv`와 목록 밖 옵션은 사람 확인이다. `diff/log/show/format-patch/archive --output`, `format-patch -o`, `config --file/-f`, `bundle create`의 출력 위치와 `sort -o/--output`(결합 `-noFILE` 포함), `uniq`의 두 번째 이후 피연산자, `tree -o`를 파일 쓰기로 검사한다. 상태 파일은 금지, `.git/hooks` 등 Git 내부 파일은 사람 확인이다. 출력 위치가 불명확하거나 xargs/find가 이 도구들에 동적 인수를 공급하면 자동 허용하지 않는다. Git 설정의 명확한 읽기 모드(`--get`·`--list`)는 출력 파일 쓰기로 보지 않는다.
  - `cmd /c`의 `%NAME%`·`!NAME!`(부분 문자열·치환 포함)에서 비밀 변수 이름을 찾으면 금지하고, 해석하지 못한 확장은 사람 확인이다. PowerShell `$env:NAME` 출력 및 `Get-ChildItem env:`·별칭·와일드카드 환경 조회도 검사한다. 실제 환경 변수 값은 읽지 않는다. 비밀 이름 판별은 이름 패턴에 의존하므로 평범한 이름에 저장된 비밀값과 동적으로 구성한 이름을 모두 식별하지는 못한다.
  - Python 스크립트 자체는 기준과 같지만 형제 `.py`가 다르면, 차단 안내에 원인이 된 파일 이름과 모듈 가림 위험을 표시한다. 형제 파일 검사는 유지하며, 기준에 반영되기 전에는 사람 확인이 필요하다(Claude 확인 창, Codex 차단 후 사용자 직접 실행).
  - 실행 전에 알 수 없는 것: 허용 목록으로 실행되는 테스트 코드 자체(`python -m unittest`가 읽는 테스트 파일, `npm test`가 부르는 vitest 설정·파일 — 기준과 같은 package.json 스크립트 본문은 믿는다), PATH·셸 함수 바꿔치기, 이미 상속된 환경, `.git/hooks` 안 기존 훅, 읽기 명령으로 둔 도구의 드문 실행 옵션(목록에 없는 것). Git 변경 명령 전체의 옵션은 허용 목록 방식으로 전환하지 않았으며 알려진 실행·출력 옵션을 차단한다. 셸·도구 버전별 문법 전체를 구현한 샌드박스는 아니다.
  - CI의 append-only 검사는 **기존 승인이 바뀌거나 지워지는 것**만 잡는다. 새 승인이 정말 사용자에게서 왔는지는 증명하지 못한다 — 그건 가드(`am approve`는 사람 확인)에 기댄다.
  - 비밀값 유출·외부 저장소 변경을 CI가 막지는 못한다(가드가 실행 전에 막는 것이 전부).
  - 그래서 서버가 강제하는 마지막 겹이 필요하다: GitHub main 보호 규칙(PR·CI 통과 없이는 main에 못 들어감). 저장소 설정 변경이라 **사용자 승인 후 적용 — 아직 적용 안 됨**.
- **두 번째 그물(tripwire)**: 해석기가 명령을 볼 때마다 "봤다" 표시(`git:push`, `gh:pr.merge`, `known`, `build`…)를 남긴다. 명령줄(코드로 실행되는 인용문 포함, 커밋 메시지 같은 일반 인용문 제외)에 위험 단어(push·merge·approve·배포 도구·environ·project.json·no-verify·DB 변경어)가 있는데 그 단어를 설명하는 표시가 없으면 판단 불가로 사람에게 넘긴다. 명령 이름만 적은 `cmd:<이름>` 표시는 설명으로 치지 않는다. 기본 ask 이후에는 겹으로 남은 안전망이다.
- 교차 검증 기록(codex): 1차 우회 13건(`VerifierFindingsTest`) → 2차 11건·과잉 차단 4건(`VerifierRound2Test`) → 3차 9건·과잉 차단 3건(`VerifierRound3Test`: 붙여 쓴 옵션, 셸 조건문·역슬래시, 실행기 옵션, gh URL·-R 붙여쓰기, git -CX·--git-dir·core.hooksPath, 2> 리다이렉트, 상태 파일 rm/mv, done 뒤 실패 검증, 기간 끝난 에이전트 재배정). 3차부터는 사례별 수정과 함께 두 번째 그물을 더했다. 4차(`BuildAllowlistTest.test_r4_*`)에서 사례별 차단을 멈추고 "모르는 것은 허용하지 않는다(기본 ask)"로 구조를 바꿨다. 각 재현이 테스트로 남아 있고, `scripts/check_guard_mutations.py`가 허용 조건 하나씩을 지워 테스트가 잡는지 본다.

## 6. 결정
- **CLI는 Python 표준 라이브러리** — intaeng 스크립트와 같은 방식, 설치 없이 Claude·Codex 어디서나 `python -m am`.
- **디스패치는 Orca에 맡긴다** — worker-start가 워크트리 생성·에이전트 실행·완료 메일·질문을 이미 한다. `am`은 dispatch id만 기록.
- **기획 문서는 레포 생성 전 매니저 레포에** — 요구사항 10(다른 노트북)과 레포 생성 승인 전 기획을 함께 만족.
- **기기 경로는 git 밖** — 같은 project.json을 노트북마다 다른 폴더에서 쓴다.
- **승인은 기록이지 우회가 아님** — `am approve`는 사용자가 OK한 뒤에만 쓴다(AGENTS.md).

## 7. 개발 계획
| # | 내용 | 담당 | 상태 |
|---|---|---|---|
| 1 | `am` 핵심: new·list·status·phase·approve·require·set·task·restore + 테스트 | claude(매니저) | 완료 |
| 2 | `am doctor` — 도구 설치·gh 로그인·Orca runtime 확인 | **codex** (첫 위임) | 완료 — 매니저 검증에서 Windows .cmd 버그 1건 발견 → 같은 워커가 수정 |
| 3 | `am brief <slug> <task>` — `docs/delegate-template.md`를 채운 지시문 파일 생성 | codex | 예정 |
| 4 | `am dispatch` — brief + `orca orchestration worker-start` 실행 + dispatch 기록 한 번에 | claude | 예정 |
| 5 | `am verify` — 워크트리에서 test_cmd 실행·diff 범위 확인·결과 기록 | codex | 예정 |
| 6 | 첫 실제 프로젝트로 끝까지 리허설(작은 웹앱) | 전체 | 예정 |
| 7 | 매니저 레포에 intaeng 지식베이스(규칙·CI) 적용 여부 결정 | 사용자 | 질문 |
| 8 | 클라우드 실행(Orca 원격 환경 `--environment`) | — | 나중 |
| 9 | 역할 4계층·승인 3분류·신뢰 계층·`am guard`(실행 시점 권한 검사)·`am task verify`·`am report`·CI | claude(매니저) | 완료 |
| 10 | Codex 워커에 가드 연결 — Codex 훅 형식 확인 후 프로젝트 레포에 설치 | codex | 예정 (Codex는 `pre_tool_use` 훅 지원 확인, 레포 단위 설정 위치는 미확인) |
| 11 | `am doctor`에 가드 설치 여부(`~/.config/agent-manager/home`, 레포 훅) 확인 추가 | codex | 예정 |
