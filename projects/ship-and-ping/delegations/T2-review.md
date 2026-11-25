# 쉽앤핑 T2 검증 (교차 검증 — 구현은 Codex)

너는 검증 에이전트다. **코드를 고치지 않는다. 지적만 한다.** 커밋·push·머지·PR 댓글 금지.

대상: PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/2 (브랜치 `feat/T2-worker-poc`)
기준: 기능명세서 4장(수집·정제·저장 형태)·5장(수신 방식)·10장 C4·C5, `db.md`의 `stats_5m`, 지시문 `prompts/tasks/T2.md`, `worker/BENCH.md`
함께 볼 것: PR #3(`feat/T3-db-schema`)의 `supabase/README.md`에 적힌 `ingest_batch` payload 형식(T2 집계 결과와 같은 이름·구조여야 함). `gh pr diff 3 -R ship-and-ping/ship-and-ping-backend`로 읽는다.

## 명령 규칙 (꼭 지킬 것 — 어기면 사람 확인 창에 멈춘다)
- 셸 변수, 명령 치환(`$(…)`), heredoc, `awk`·`python` 등 인터프리터 실행, 파일 리다이렉트(`>`)를 쓰지 마라. 경로를 그대로 써서 명령을 하나씩 실행하고, 파일 읽기는 Read, 검색은 Grep 도구.
- reviewflow 스크립트가 경로를 출력하면 그 경로를 문자 그대로 다음 명령에 쓴다.
- 꼭 필요한 명령이 확인을 요구하면 실행하지 말고 `orca orchestration ask`로 매니저에게 물어라.
- `cargo` 빌드·테스트는 다시 돌리지 않는다(CI 결과를 근거로).

## 할 일
1. `/reviewflow:review`로 이 PR 리뷰(정확성·테스트·보안/시크릿·프로젝트 규칙 4관점, 지적 재확인).
2. 추가 확인:
   - 정제 규칙이 4.3대로인지(이메일·전화·Bearer·sk_·eyJ 가림, 숫자·UUID·긴 토큰 → `:id`, 쿼리 제거, 300자), 빠져나가는 개인정보 경로
   - 입력 경계(64KB·100건, ts ±24h, 이상한 status·duration), 413/400/401 분기
   - hist 16구간 경계가 `db.md`와 같은지, 5분 칸 계산(시간대·경계)
   - **T3 `ingest_batch` payload 형식과 일치하는지** — 필드 이름·단위·구조 차이를 표로
   - `BENCH.md`의 측정이 측정값과 추정을 구분하는지, 10ms 판단 근거가 타당한지
   - `worker/bench_http.py`가 레포 규칙(비밀값·외부 전송)에 문제없는지
   - 비밀값 커밋 여부, CI 외부 액션 SHA 고정
3. 커밋 형식(`타입: 내용`, feat·fix·docs·test·chore·refactor) 확인.

## 보고 (마지막 메시지, 한국어)
- 판정: tests pass/fail, review pass/fail, security pass/fail
- T2↔T3 형식 비교 표
- 심각도 순 지적(파일:줄, 무엇·왜)
- 확인한 명령과 결과
