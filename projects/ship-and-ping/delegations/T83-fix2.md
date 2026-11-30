# T83 수정 2 — PR #78 재검수 지적(중간 1) 반영 (브랜치 fix/T83-no-baseline-slow, 머지 금지)

너는 작업 에이전트(Claude Code)다. 같은 브랜치에 커밋, 일반 push → worker_done. **병합·운영 DB 적용 금지.**
셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read·Write·Edit 도구를 사용하세요(sed -i·heredoc 금지, 커밋 메시지는 Write로 파일에 쓰고 `git commit -F`). check-deliverables.sh는 가드에 막히니 돌리지 말 것. 로컬 DB 명령이 막히면 CI(gh pr checks 78)로 확인. 가드에 막히면 `orca orchestration ask`.

## 먼저 읽기
재검수 보고: `/private/tmp/claude-501/-Users-gimtaehyeong-orca-workspaces-ship-and-ping-backend-ship-and-ping-T83-review2/2501b3bc-feef-479c-a5f6-3a923322f9da/scratchpad/T83-review2.md`

## 고칠 것 (테스트 먼저)
1. [중간] migration 83-89행: quiet(요청이 없어서 below_since로 닫힘)로 닫힌 2초 하한 문제도 dismissed와 같은 범위(같은 opened_version + 닫은 지 7일 안)로 재열림을 막는다. 그래야 원래 2초 넘게 걸리고 가끔 몰아 쓰는 기능이 쓸 때마다 다시 열려 알림이 가지 않는다. 단, 속도가 회복돼 '해결(resolved)'된 경우와 새 버전·7일 뒤 재발은 다시 열린다.
2. `/batch-new` 등 관련 기대값과 ADR 29행·남은 위험 문장을 이 동작에 맞게 고친다.
3. [낮음] p50=2000ms 경계 테스트 추가(정확히 2초일 때 열리는지 규칙대로).

## 보고 (worker_done)
고친 내용, 새·바뀐 테스트, CI 결과(gh pr checks 78), 커밋.
