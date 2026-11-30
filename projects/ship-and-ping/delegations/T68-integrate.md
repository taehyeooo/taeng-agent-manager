# T68 통합 — T67 병합 위에 외부 확인 맞추기 (같은 브랜치 PR #64, 머지 금지)

너는 작업 에이전트(Codex)다. 브랜치 `feat/T68-external-probe`(PR #64)에 최신 `origin/main`(T67 PR #63 병합 포함)을 병합하고 충돌·의미 충돌을 고친다. 셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read·Write 도구를 사용하세요. 먼저 prompts/tasks/T68.md, PR #63·#64 본문을 읽어라. cargo·Docker DB 테스트는 로컬에서 돌리지 말고 CI로 확인한다. **PR 병합 금지.**

## 반드시 지킬 것
1. 마이그레이션 순서: 운영 적용은 20261129006503(T67) → 20261130000100(T68). 000100이 006503 위에서 그대로 적용돼야 한다.
2. 000100이 `evaluate_app`을 다시 정의하는 부분(약 344·349줄)이 T67의 과부하 전용 회복 조건과 트래픽 감소 예외를 덮어쓰지 않게 한다. T67 최종 정의를 기준으로 외부 확인 신호만 더한다.
3. `signals_for`를 이름 바꾸거나 다시 만들면 `private.evaluation_signals` 뷰도 마지막에 다시 만든다(뷰가 옛 함수를 가리키지 않게).
4. 혼합 회귀 테스트: T67 테스트(partial_stall_saturation.sql, partial_stall_replay.sql)와 T68 테스트가 같은 DB에서 둘 다 통과. 외부 확인 실패 + 부분 멈춤이 같이 있을 때 문제가 한 번만 열리고, 과부하 회복 규칙이 유지되는지 테스트 하나 추가.
5. 같은 브랜치 일반 push(강제 push 금지) → `gh pr checks 64` 전부 통과 → worker_done.

## 보고
`orca orchestration worker_done`: 병합 충돌 파일, 의미 충돌 처리 방법(파일:줄), 추가 테스트, CI 결과.
