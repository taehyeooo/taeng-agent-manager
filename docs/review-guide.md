# 리뷰 가이드 — 검증 워커와 review.json (T21 2단계, 2026-12-10)

검증은 구현한 세션과 **다른 세션**의 검증 워커가 한다(다른 모델을 쓸 수 있으면 다른 모델). 검증 워커는 결과를
자기 작업 폴더의 `.am-review/review.json`에 쓰고, 매니저가 `am review record`로 검사·판정·기록한다.
판정 규칙과 병합 등급은 [AGENTS.md '신뢰 계층'](../AGENTS.md)과 [architecture.md](architecture.md)가 기준이다.

## 흐름

1. 작업 워커: 구현·테스트·초안 PR([작업 워커 지시문 템플릿](delegate-template.md)).
2. 매니저: 검증 워커 지시문(아래 템플릿)에 **검증 모델과 검증할 커밋 40자리를 적어 준다.** 작업자는 어느 모델을 쓸 수 있는지
   스스로 판단하지 않는다 — 다른 모델을 쓸 수 있으면 다른 모델, 못 쓰면 같은 모델의 다른 세션은 매니저가 정한다.
   - `reviewer` 값은 `<모델>:<dispatch id 전체, 예: ctx_1a2b3c>`다. dispatch id는 `worker-start`를 실행한 뒤에야 나오므로 매니저가
     지시문에 미리 넣을 수 없다 — **검증 워커가 자기 dispatch id**(시작 안내문의 `--dispatch-id` 값, `ctx_`로 시작하는 값 전체)를
     넣어 쓴다. `ctx_`를 한 번 더 붙이지 않는다(`claude:ctx_ctx_…`는 형식 오류로 거절된다).
   - 매니저는 기록할 때 `--by`로 같은 값(검증 워커의 dispatch id)을 넘기고, `am review record`가 review.json의 reviewer와 같은지,
     구현 dispatch(예전 것 포함)와 다른지 검사한다.
3. 검증 워커: reviewflow 4관점(정확성·테스트·보안/시크릿·규칙)과 검증자 재확인 → 지적을 **review.json의 `findings`에 바로** 쓰고
   의도·아키텍처·테스트 평가를 더해 자기 작업 폴더의 `.am-review/review.json`에 쓴다. **커밋하지 않는다**(`.gitignore`).
   - reviewflow의 `review.sh record`(작업 폴더 밖 실행 폴더에 결과 쓰기)는 가드가 막으므로 **건너뛴다** — 실행 폴더의 findings를 옮겨 적는 대신 review.json에 바로 쓴다.
4. 매니저 — 먼저 미리 보기, 문제없으면 기록:
   ```
   python -m am review record <slug> <작업> --review-json <검증 워커 작업 폴더>/.am-review/review.json \
     --by <모델>:<검증 워커 dispatch id 전체, 예: ctx_1a2b3c> --head <40자리> --tests pass|fail|skip --security pass|fail|skip --dry-run
   ```
   - `--dry-run`: 모든 검사와 판정 계산을 하고 결과만 출력한다. 상태 파일·복사본에는 아무것도 쓰지 않는다.
     🟢/🟠여도 병합 명령은 출력하지 않는다("기록 후 안내") — 저장되지 않은 판정이라 그 명령은 자동 병합으로 인정되지 않는다.
   - 같은 명령을 `--dry-run` 없이 다시 실행하면 위험 점수를 다시 계산(GitHub에서 새로 가져옴)하고 review.json을 검사한 뒤 판정·검증을 한 번에 기록한다.
   - `--review-json`은 그 프로젝트 레포나 그 레포의 작업 폴더(git worktree)의 `.am-review/` 아래 파일만 받는다(링크로 밖을 가리켜도 거절).
   - 못 한 검사는 `skip`(예: Docker가 없어 테스트를 못 돌림). skip만으로 pass가 아닌 경우는 수정 루프를 세지 않는다.
   - review.json은 `projects/<slug>/reviews/<작업>-<회차>.json`으로 복사된다.
   - review 값(pass/fail)은 넣지 않는다 — 판정에서 나온다(아래).
5. 🟢/🟠 → PR을 ready로 바꾸고 병합 규칙대로(병합 명령은 기록 출력에 나온다). 🔴 → 초안 유지, `am review show <slug> <작업>`으로 사용자에게 보고.
6. 실패(tests·review·security 중 하나라도 fail) → `am task round <slug> <작업>` → 같은 워커에 수정 요청(같은 PR에 커밋 추가).
   수정 루프는 최대 3회(에이전트 교체 포함). 같은 head에 같은 결과를 다시 기록하면 세지 않는다. `am task round`가 종료 코드 1로 거절하면 사용자에게 보고한다.
7. `am review score`를 다시 돌려도 head·판정 규칙 버전이 같고 새 위험 등급이 검증 판정보다 나쁘지 않으면 검증 판정(`source: review`)은 그대로다.
   head가 바뀌었거나, 판정 규칙 버전이 달라졌거나, 같은 head라도 main의 규칙·설정이 바뀌어 위험 등급이 더 나빠졌으면 새 위험 판정이 남고
   예전 검증 판정은 무효(`superseded_review`, 이유 포함)로 표시된다 — 지금 판정은 위험 점수만이라 사람이 병합하거나, 다시 검증해 기록한다.
   위험 점수만으로는 병합 명령을 안내하지 않는다.

## 서비스 레포의 Actions 라벨과 점수 복사본 (T23)

서비스 레포에는 PR마다 위험 점수를 계산하는 Actions가 있다(설치 묶음 [`kit/service-review/`](../kit/service-review/README.md)).
점수 코드는 매니저 레포 `am/review_core.py`의 복사본(`.github/review/review_risk.py`, `am review export`로 만든다)이라 매니저 점수와 같다.

| 무엇 | 매니저가 하는 일 |
|---|---|
| PR의 `risk:low\|medium\|high` 라벨 | `am review score`/`record`가 읽어 매니저 위험 등급과 비교하고 **높은 쪽**을 위험 등급으로 쓴다. 기록에 `manager_grade`·`actions_grade` 둘 다 남는다. 라벨이 없으면 매니저 값만(경고 한 줄) |
| 복사본 버전 | 병합 전 `am review copy-check <slug>` — 같음 / 다름 / 없음 / 모름. 복사본이 있는 레포에서 다르면 자동 병합하지 않는다("점수 복사본 버전 다름 — 맞추는 PR 먼저"). '없음'은 origin/main을 읽었고 복사본이 아직 없을 때만(지금처럼). **'모름'**(로컬 레포가 없거나 git으로 origin/main·파일 목록·복사본을 읽지 못함, 종료 코드 1)도 자동 병합하지 않는다 — 맞추는 PR이 아니라 읽기 문제(레포 경로, fetch)를 먼저 고친다 |
| 판정 표 댓글 | `<!-- review-risk -->`로 시작하는 댓글 하나(커밋마다 갱신). 참고용 — 검증 판정은 `am review record` |

라벨·댓글은 표시용이다. 워커는 위험 점수를 스스로 매기지 않는다. 서비스 레포 작업자가 복사본을
`python3 -I .github/review/review_risk.py ...`로 직접 돌리면 가드가 막는다 — 로컬 실행은 매니저의 `am review score`로 대신한다.

작업 브랜치 이름(T24): `am task set --branch`·`am review score`·검증 head 확인은 같은 규칙(`am/review.py`의 `valid_branch`)을 쓴다.
git이 받는 이름 중 fetch refspec·셸에 안전한 것 — `타입/#이슈-설명`(`#`)·`+`·`@`는 받고, `-`로 시작·`..`·`:`·`^`·`~`·`?`·`*`·`[`·`\`·
공백·제어 문자·`@{`·`.lock`으로 끝남·`/`로 시작·끝은 거절한다.

## 검증 워커 지시문 템플릿

```
# <slug> <작업> 검증 — PR #<번호>

이 작업은 검증만 한다. 코드는 고치지 않는다(지적만).
셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read·Write 도구를 사용하세요.
검증 모델: <claude|codex>                           (매니저가 채움)
reviewer 값: <모델>:<dispatch id 전체, 예: ctx_1a2b3c>  (검증 워커가 채움 — 시작 안내문의 --dispatch-id 값을 그대로, ctx_를 더 붙이지 않는다)
검증할 커밋: <40자리>                               (매니저가 채움 — GitHub의 PR head)

1. 작업 폴더에서 PR 브랜치를 받아 git rev-parse HEAD가 위 '검증할 커밋'과 같은지 확인한다. 다르면 멈추고 묻는다.
2. reviewflow(/reviewflow:review)로 4관점 리뷰 + 검증자 재확인을 돌린다.
   review.sh record(작업 폴더 밖 실행 폴더에 쓰기)는 건너뛴다 — 가드가 막는다.
3. 지적을 이 작업 폴더의 .am-review/review.json의 findings에 바로 쓰고, 의도·아키텍처·테스트 평가를 더한다
   (형식·평가 기준: docs/review-guide.md). .am-review/는 커밋·push하지 않는다.
   - reviewer는 위 형식(예: claude:ctx_1a2b3c), head_sha는 위 커밋, pr은 PR 번호(숫자)
   - 여러 관점에 걸친 지적은 대표 관점 하나를 lens에. 재확인 결과가 PLAUSIBLE인 높음도 높음으로 둔다.
4. 테스트 명령(<test_cmd>)을 직접 돌려 결과를 확인한다.
5. 보고(worker_done): review.json 경로, reviewer 값, 검증한 커밋 40자리, 테스트 결과, 지적 수(높음·중간·낮음), 전체 의견 한 줄.
```

## review.json 형식

```json
{
  "version": 1,
  "pr": 42,
  "head_sha": "0123456789abcdef0123456789abcdef01234567",
  "reviewer": "claude:ctx_1a2b3c",
  "intent": "PR이 하려는 일을 2~3문장으로",
  "architecture": "구조가 어떻게 바뀌는지 — 새 모듈, 바뀐 경계, 데이터 흐름",
  "assessments": {
    "intent": {"grade": "green", "reason": "요구사항과 일치"},
    "architecture": {"grade": "orange", "reason": "상태 파일을 두 곳에서 고침"},
    "tests": {"grade": "green", "reason": "실패 경로 테스트 있음"}
  },
  "findings": [
    {"severity": "중간", "lens": "테스트", "location": "am/state.py:120",
     "summary": "예외 경로 테스트 없음", "scenario": "브랜치가 지워진 뒤 done으로 바꾸면 …"}
  ],
  "dropped": 1
}
```

검사(하나라도 어기면 기록 거절):

| 칸 | 규칙 |
|---|---|
| 키 | 맨 위는 위 9개만, 빠지거나 더 있으면 거절 |
| `version` | `1` |
| `pr` | 양의 정수 — 작업의 PR 번호와 같아야 |
| `head_sha` | 소문자 40자리 — `--head`, 다시 계산한 GitHub 작업 브랜치 head와 같아야 |
| `reviewer` | `<claude\|codex>:ctx_<16진수>`(콜론 뒤는 검증 워커의 dispatch id 전체) — `--by`와 같아야, 구현 dispatch(예전 것 포함)와 달라야, 다른 모델을 쓸 수 있으면 구현 모델과 달라야 |
| `intent`·`architecture` | 비어 있지 않은 글자, 2000자 이하 |
| `assessments` | `intent`·`architecture`·`tests` 세 칸, 각각 `grade`(green\|orange\|red)·`reason`(1000자 이하) |
| `findings` | 200개 이하. 각 항목 `severity`(높음\|중간\|낮음)·`lens`(정확성\|테스트\|보안\|규칙)·`location`(300자)·`summary`(1000자), 선택 `scenario`(2000자)·`verdict`(CONFIRMED\|PLAUSIBLE). 그 밖의 키(reviewflow의 `evidence`·`id`·검증 결과 등)는 넣어도 되고 판정·보고에 쓰지 않는다(무시) |
| `dropped` | 0 이상의 정수 — 검증자 재확인에서 버린 지적 수 |
| 파일 | 512KB 이하, UTF-8 JSON, 프로젝트 레포·그 작업 폴더의 `.am-review/` 아래 |

쓰는 법:

- `lens`: 여러 관점에 걸친 지적은 대표 관점 하나만 적는다(나머지는 `summary`에 "(정확성·보안 공통)"처럼).
- `verdict`: 검증자 재확인 결과. **PLAUSIBLE인 높음도 높음으로 센다**(안전한 쪽) — 낮추고 싶으면 `severity`를 근거와 함께 바꾼다.
- `assessments.*.grade` 기준:

| grade | 언제 |
|---|---|
| `green` | 문제 없음 |
| `orange` | 확인이 필요하거나 불명확함 |
| `red` | PR 설명과 diff가 어긋남 · 지원되는 경계·인터페이스를 깸 · 필요한 검사를 없애거나 무력화함 |

### 예시 (T21 검증에서 실제로 쓴 review.json을 줄임, 해시·dispatch는 예시 값)

```json
{
  "version": 1,
  "pr": 42,
  "head_sha": "0123456789abcdef0123456789abcdef01234567",
  "reviewer": "claude:ctx_1a2b3c",
  "intent": "리뷰 위험 판정 2단계(T21). 검증 워커가 쓴 review.json을 am review record로 검사해 위험 점수와 합친 검증 판정(source: review)을 남기고, 자동 병합은 이 판정이 🟢일 때만 하게 한다.",
  "architecture": "am/review.py에 review.json 형식 검사·결합 검사·판정 합치기·보고와 규칙 파일 해석이 추가되고, am/cli.py에 review record/show와 task round 명령이 생긴다. 판정 기록은 project.json의 review_verdict 하나를 am review score와 am review record가 함께 쓴다.",
  "assessments": {
    "intent": {"grade": "green", "reason": "PR 본문·review-guide·AGENTS.md 요구와 매니저 결정이 코드에 반영됨."},
    "architecture": {"grade": "orange", "reason": "review_verdict 한 칸을 score와 record가 덮어써서, score를 다시 돌리면 검증 판정이 사라짐."},
    "tests": {"grade": "green", "reason": "651개 테스트 통과. 빠진 것은 앞단 거절·깊이 경계 등 낮음 수준."}
  },
  "findings": [
    {"severity": "중간", "lens": "정확성", "location": "am/cli.py:95",
     "summary": "am review score가 기존 source:review 판정을 risk-only로 덮어쓴다(정확성·보안·규칙 공통).",
     "scenario": "검증 내용으로 🔴인 작업에서 am review score를 다시 돌리면 --review pass 직접 입력이 받아들여진다.",
     "verdict": "CONFIRMED"},
    {"severity": "중간", "lens": "보안", "location": "am/review.py:187",
     "summary": "@ 불러오기를 git show로 읽어 심볼릭 링크를 따라가지 못한다.",
     "scenario": "CLAUDE.md가 AGENTS.md를 가리키는 링크인 레포에서 AGENTS.md만 바꾼 PR이 🟢 문서로 판정된다.",
     "verdict": "CONFIRMED"},
    {"severity": "낮음", "lens": "보안", "location": "am/review.py:198",
     "summary": "is_rule_file이 불러온 경로를 대소문자까지 정확히 비교한다.",
     "scenario": "CLAUDE.md에 @agents.md, 실제 파일 AGENTS.md면 macOS Claude는 읽지만 판정은 문서로 본다.",
     "verdict": "PLAUSIBLE", "id": "F14", "evidence": "reviewflow 추가 키 — 무시된다"}
  ],
  "dropped": 0
}
```

## 판정 규칙

- 전체 판정 = 가장 나쁜 신호: 위험 점수 등급, 평가 3개, 지적(높음 → 🔴, 중간 → 🟠, 낮음 → 영향 없음).
- 지적의 위치가 바뀐 파일 밖이어도 그대로 센다(높음이면 🔴).
- 검증자는 위험 점수보다 낮출 수 없다(가장 나쁜 것을 고르므로).
- 🔴 이유를 둘로 나눈다(매니저 결정 2026-12-10):

| 🔴 이유 | review | 수정 루프 | 병합 |
|---|---|---|---|
| 검증 내용(지적 높음 또는 평가 red) | fail | +1 | 고친 뒤 다시 검증 |
| 위험 점수만(고정 🔴·규칙 파일 등, 검증 내용은 🔴 아님) | pass | 세지 않음 | 자동 병합 안 됨 — 사용자 승인으로 사람 병합 |

- 보안 관점 높음 지적이 있으면 security는 fail로 강제된다.
- `am task verify --review pass` 직접 입력은 검증 내용으로 🔴인 판정이 있으면 거절된다.
- 자동 병합은 이 검증 판정(`source: review`)이 🟢(사용자 `merge_auto`에 있으면 🟠)이고 판정 head = 검증 head = 병합 명령 head일 때만.

## 🔴 보고 예시 (`am review show`)

```
## app T3 리뷰 판정 — 🔴 red (PR#42)

### 의도
로그인 토큰 갱신을 서버 쪽으로 옮긴다.

### 아키텍처
토큰 갱신이 앱에서 API 서버의 /auth/refresh로 옮겨 간다.

### 전체 판정과 이유
- 전체: 🔴 red
- 🔴 이유: 검증 내용(지적 높음·평가 🔴)
- 위험 점수 🟠 65점 (sensitive)
- 의도 평가 🟢: 요구사항과 일치
- 아키텍처 평가 🟠: 토큰 저장 위치가 두 곳
- 테스트 평가 🟢: 갱신 실패 테스트 있음
- 지적 높음 1 · 중간 0 · 낮음 2
  - 위험 점수 이유: 민감 경로 (기존 파일 수정): src/auth/refresh.ts
- 수정 루프: 1/3

### 지적
| 심각도 | 관점 | 위치 | 내용 | 실패 상황 |
|---|---|---|---|---|
| 높음 | 보안 | src/auth/refresh.ts:31 | 갱신 토큰을 로그에 남김 | 서버 로그를 보는 사람이 토큰을 얻음 |
```

사용자에게는 이 출력을 그대로 보여 주고, AGENTS.md의 승인 요청 형식으로 "고치게 할까요 / 그대로 병합할까요"를 묻는다.
