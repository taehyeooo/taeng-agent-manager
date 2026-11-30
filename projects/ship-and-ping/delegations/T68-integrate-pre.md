# T68 선행 통합 — T67 브랜치 위에 외부 확인 맞추기 (새 브랜치·초안 PR, 머지 금지)

너는 작업 에이전트(Claude Code)다. T67(PR #63)은 지금 5차 수정 중이고 바뀌는 곳은 `supabase/migrations/20261129006503_partial_stall_saturation.sql`의 급감 시작·CPU 근거 계산과 그 테스트뿐이다. T67 병합을 기다리지 않고 통합을 미리 끝내 두는 게 목표다. 셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read·Write 도구를 사용하세요. 로컬 Docker·cargo 테스트는 돌리지 말고(맥 CPU) CI로 확인한다.

## 할 일
1. 작업 폴더에서 `origin/feat/T68-external-probe`(5c1bc58) 기준 새 브랜치 `integrate/T68-on-T67`을 만들고 `origin/fix/T67-partial-stall-saturation`을 병합한다.
2. 마이그레이션 순서: 운영 적용은 20261129006503(T67) → 20261130000100(T68). 000100이 006503 위에서 그대로 적용돼야 한다.
3. 000100이 `evaluate_app`을 다시 정의하는 부분(약 344·349줄)이 T67의 과부하 전용 회복 조건과 트래픽 감소 예외를 덮어쓰지 않게, T67 최종 정의를 기준으로 외부 확인 신호만 더한다. 006503의 급감 판정 함수 본문은 000100에서 복사·재정의하지 마라(T67 5차 수정이 그 본문을 바꾸므로, 재정의하면 나중에 다시 충돌한다).
4. `signals_for`를 이름 바꾸거나 다시 만들면 `private.evaluation_signals` 뷰도 마지막에 다시 만든다.
5. 혼합 회귀 테스트 하나 추가: 외부 확인 실패 + 부분 멈춤이 같이 있을 때 문제가 한 번만 열리고 과부하 회복 규칙이 유지되는지.
6. `integrate/T68-on-T67` 브랜치를 일반 push하고 main 대상 **초안(draft) PR**을 만들어 CI를 돌린다(본문에 "T67·T68 통합 확인용, 병합하지 않음"). `gh pr checks`로 결과 확인. 실패하면 고쳐서 다시.
7. push 전 비밀값 검사(키·토큰 문자열 없는지).

## 동시에 도는 작업 — 건드리지 말 것
- 윈도우 Codex가 `fix/T67-partial-stall-saturation`에서 006503과 supabase/tests/partial_stall_*.sql을 고치는 중. 그 브랜치에 push하지 마라.
- `feat/T68-external-probe` 브랜치에도 push하지 마라(T67 병합 뒤 매니저가 옮긴다).

## 보고
`orca orchestration worker_done`: 충돌 파일, 의미 충돌 처리(파일:줄), 추가 테스트, 초안 PR 번호와 CI 결과. **PR 병합 금지.**
