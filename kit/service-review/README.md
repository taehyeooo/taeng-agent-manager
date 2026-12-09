# 서비스 레포 리뷰 위험 점수 설치 묶음 (T23)

서비스 레포(trova-backend, trova-app, trova-frontend 등)에 PR마다 위험 점수를 계산하는 GitHub Actions를 넣는다.
T24~T26 작업 워커가 이 폴더를 보고 그 레포에 복사한다. 점수 코드 원본은 매니저 레포의 `am/review_core.py`(`am/review.py`가 쓴다)다.

| 이 폴더의 파일 | 서비스 레포에 둘 위치 | 바꿀 자리 |
|---|---|---|
| (만든다) `python -m am review export` 결과 | `.github/review/review_risk.py` | 없음 — 손으로 고치지 않는다 |
| `review-risk.yml` | `.github/workflows/review-risk.yml` | 없음 |
| `pull_request_template.md` | `.github/pull_request_template.md` | `<테스트 명령>` |
| `REVIEW.md` | `REVIEW.md` | `<레포 이름>`, 목적, 규칙 R-01…, 검사 명령 |
| `CODEOWNERS` | `.github/CODEOWNERS` | 없음 (표시용) |
| (선택) 레포별 위험 경로 | `.github/review-risk.json` | REVIEW.md '위험 경로'의 형식 |

## 설치 순서

1. 서비스 레포의 작업 폴더(새 브랜치)에서 매니저 레포의 export로 복사본을 만든다(매니저 레포 루트에서 실행, 출력 경로는 서비스 레포 작업 폴더):
   ```
   python -m am review export <서비스 레포 작업 폴더>/.github/review/review_risk.py
   ```
   첫 줄이 `# review_risk version=<버전> sha256=<본문 해시>`인지 본다. 같은 코드·설정이면 몇 번 만들어도 같은 바이트다.
2. 위 표대로 나머지 파일을 복사하고 바꿀 자리를 채운다. 레포만의 위험 경로가 있으면 `.github/review-risk.json`을 만든다.
3. 로컬에서 한 번 돌려 본다(표준 라이브러리만, 레포 밖 파일을 읽지 않음):
   ```
   python3 .github/review/review_risk.py --base origin/main --head HEAD
   python3 .github/review/review_risk.py --base origin/main --head HEAD --markdown
   ```
4. 초안 PR을 올린다. 이 PR은 고정 🔴 경로(`.github/workflows/`, `REVIEW.md`, `CODEOWNERS`, 복사본)를 바꾸므로 `risk:high`가 붙고 사람이 병합한다.

## 확인 방법

- PR의 Actions 탭에 `review-risk` 작업이 돌고, `risk:low|medium|high` 라벨 하나와 `<!-- review-risk -->`로 시작하는 판정 표 댓글 하나가 생긴다. 커밋을 더 올리면 같은 댓글이 갱신되고 다른 `risk:*` 라벨은 떨어진다.
- 포크에서 온 PR은 토큰이 읽기 전용이라 라벨·댓글 없이 결과만 작업 요약에 남는다.
- 매니저 레포에서 `python -m am review copy-check <slug>` → `같음`이어야 한다. `다름`이면 그 레포 main의 복사본이 지금 export와 다르다 — 그 레포의 PR은 자동 병합하지 않고, 위 1번으로 맞추는 PR을 먼저 올린다. `모름`(로컬 레포가 없거나 git으로 읽지 못함)도 자동 병합하지 않는다 — 읽기 문제를 먼저 고친다.

## 지키는 것

- 워크플로는 `actions/checkout`·`actions/setup-python`만(커밋 SHA로 고정) 쓰고, 권한은 `contents: read`·`pull-requests: write`·`issues: write`뿐이다. 외부 서비스 호출, 머지·승인 명령이 없다.
- 점수는 base 커밋의 복사본과 base의 `.github/review-risk.json`으로 계산한다 — PR이 바꾼 복사본·설정은 그 PR의 라벨 계산에 쓰지 않는다. 워크플로는 PR 체크아웃의 코드를 실행하지 않는다: 파이썬은 base에서 꺼낸 복사본만 `python3 -I`로 작업 폴더 밖(`$RUNNER_TEMP`)에서 돌리고(PR이 넣은 `json.py` 같은 모듈이 끼어들지 않음), 라벨은 `jq`로 읽는다.
- base에 복사본이 아직 없으면(복사본을 처음 넣는 PR) 계산하지 않고 `risk:high`와 "계산 안 함" 댓글을 남긴다 — PR 쪽 파일로 계산하지 않는다.
- 남는 한계: 워크플로 파일(`.github/workflows/`)은 PR 쪽 것이 돈다(GitHub `pull_request`의 동작). 그런 PR은 고정 🔴라 사람이 보고, 라벨은 표시용이며 매니저는 자기 판정과 라벨 중 높은 쪽을 쓰므로 라벨을 낮춰도 자동 병합으로 이어지지 않는다.
- CODEOWNERS는 표시용이다. 보호 규칙(코드 소유자 승인 필수)은 켜지 않는다.
- 라벨은 참고다. 매니저는 `am review score`/`record`에서 라벨과 자기 판정을 비교해 높은 쪽을 쓴다.
