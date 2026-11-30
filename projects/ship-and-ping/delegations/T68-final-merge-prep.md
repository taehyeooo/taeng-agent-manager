# T68 최종 병합 준비 — integrate/T68-on-T67에 main 반영 (PR #65, 머지 금지)

너는 작업 에이전트(Codex)다. T67(PR #63)이 main에 squash 병합됐다(727e7f3). 셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read·Write 도구를 사용하세요. 로컬 Docker·cargo는 돌리지 말고 CI로.
1. `integrate/T68-on-T67` 브랜치(a088c44)에 `origin/main`을 병합한다. 이 브랜치는 이미 T67 최종 f78f22f를 포함하므로 내용 충돌이 없어야 한다. 충돌이 나면 T67 최종(main) 내용을 그대로 택하고 보고에 파일을 적는다.
2. `git diff origin/main...HEAD --stat`로 남은 변경이 T68 파일과 통합 수정(000100, Monitor.tsx, monitor-data.ts, external_partial_stall.sql, 위임로그)뿐인지 확인. 006503이나 partial_stall_*.sql이 diff에 나오면 안 된다.
3. 비밀값 검사 후 일반 push(강제 push 금지). PR #65 본문을 "T68 외부 확인(PR #64) + T67 통합본. #64 대신 이 PR로 병합"으로 바꾸고 `gh pr ready 65`.
4. `gh pr checks 65 --watch`로 6개 전부 통과 확인.
**PR 병합 금지.** 보고: `orca orchestration worker_done`에 병합 커밋, diff 파일 목록, CI 결과.
