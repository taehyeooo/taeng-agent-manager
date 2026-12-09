# 리뷰 가이드 — 검증 워커와 review.json (T21 2단계, 2026-12-10)

검증은 구현한 세션과 **다른 세션**의 검증 워커가 한다(다른 모델을 쓸 수 있으면 다른 모델). 검증 워커는 결과를
자기 작업 폴더의 `.am-review/review.json`에 쓰고, 매니저가 `am review record`로 검사·판정·기록한다.
판정 규칙과 병합 등급은 [AGENTS.md '신뢰 계층'](../AGENTS.md)과 [architecture.md](architecture.md)가 기준이다.

## 흐름

1. 작업 워커: 구현·테스트·초안 PR.
2. 검증 워커: reviewflow 4관점(정확성·테스트·보안/시크릿·규칙) → `findings.json`의 지적을 그대로 옮기고
   의도·아키텍처·테스트 평가를 더해 `.am-review/review.json` 작성. **커밋하지 않는다.** 검증한 커밋 40자리를 보고한다.
3. 매니저:
   ```
   python -m am review record <slug> <작업> --review-json <검증 워커 폴더>/.am-review/review.json \
     --by <모델>:ctx_<검증 dispatch> --head <40자리> --tests pass|fail --security pass|fail
   ```
   - 위험 점수를 다시 계산(GitHub에서 새로 가져옴)하고 review.json을 검사한 뒤 판정·검증을 한 번에 기록한다.
   - review.json은 `projects/<slug>/reviews/<작업>-<회차>.json`으로 복사된다.
   - review 값(pass/fail)은 넣지 않는다 — 판정에서 나온다(아래).
4. 🟢/🟠 → PR을 ready로 바꾸고 병합 규칙대로. 🔴 → 초안 유지, `am review show <slug> <작업>`으로 사용자에게 보고.
5. 실패(tests·review·security 중 하나라도 pass 아님) → `am task round <slug> <작업>` → 같은 워커에 수정 요청.
   수정 루프는 최대 3회(에이전트 교체 포함). `am task round`가 종료 코드 1로 거절하면 사용자에게 보고한다.

## 검증 워커 지시문 템플릿

```
# <slug> <작업> 검증 — PR #<번호>

이 작업은 검증만 한다. 코드는 고치지 않는다(지적만).
셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read·Write 도구를 사용하세요.

1. 작업 폴더에서 PR 브랜치를 받아 검증할 커밋을 정한다: git rev-parse HEAD (40자리, GitHub의 PR head와 같아야 함).
2. reviewflow(/reviewflow:review)로 4관점 리뷰 + 검증자 재확인을 돌린다.
3. 실행 폴더의 findings.json 지적을 그대로 옮기고, 의도·아키텍처·테스트 평가를 더해
   이 작업 폴더의 .am-review/review.json에 쓴다(형식: docs/review-guide.md). 커밋·push하지 않는다.
   - reviewer는 "<모델>:<이 워커의 dispatch id>" (예: claude:ctx_1a2b3c)
   - head_sha는 1번의 40자리, pr은 PR 번호(숫자)
4. 테스트 명령(<test_cmd>)을 직접 돌려 결과를 확인한다.
5. 보고(worker_done): review.json 경로, 검증한 커밋 40자리, 테스트 결과, 지적 수(높음·중간·낮음), 전체 의견 한 줄.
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
| 키 | 위 9개만, 빠지거나 더 있으면 거절 |
| `version` | `1` |
| `pr` | 양의 정수 — 작업의 PR 번호와 같아야 |
| `head_sha` | 소문자 40자리 — `--head`, 다시 계산한 GitHub 작업 브랜치 head와 같아야 |
| `reviewer` | `<claude\|codex>:ctx_<16진수>` — `--by`와 같아야, 구현 dispatch(예전 것 포함)와 달라야, 다른 모델을 쓸 수 있으면 구현 모델과 달라야 |
| `intent`·`architecture` | 비어 있지 않은 글자, 2000자 이하 |
| `assessments` | `intent`·`architecture`·`tests` 세 칸, 각각 `grade`(green\|orange\|red)·`reason`(1000자 이하) |
| `findings` | 200개 이하. 각 항목 `severity`(높음\|중간\|낮음)·`lens`(정확성\|테스트\|보안\|규칙)·`location`(300자)·`summary`(1000자), 선택 `scenario`(2000자)·`verdict`(CONFIRMED\|PLAUSIBLE) |
| `dropped` | 0 이상의 정수 |
| 파일 | 512KB 이하, UTF-8 JSON |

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
