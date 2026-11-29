# 쉽앤핑 T65 — PR #61 자동 검사 실패 고치기 (맥에서 이어받기, 머지 금지)

너는 작업 에이전트(Codex)다. 윈도우 작업자가 연결이 끊겨 맥에서 이어받는다. 브랜치 `fix/T63-stall-followups`(a1764cc, PR #61)를 그대로 이어서 고친다. 셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read·Write 도구를 사용하세요. 원래 지시: projects 밖 문서 대신 PR #61 본문과 커밋을 먼저 읽어라.

## 실패 1 — database
`supabase/tests/streak_followups.sql:42`가 `supabase/migrations/20261129006502_backfill_failure_results.sql`를 파일 경로로 다시 읽어(\i 등) CI 컨테이너에 그 경로가 없어 "No such file or directory" → 5개 계획 중 4개만 실행. 테스트가 마이그레이션 파일을 경로로 읽지 않게 바꾸되(예: 백필 로직을 함수로 두고 테스트에서 호출), 적용 직전 실패 누락 반례 검증은 유지.

## 실패 2 — examples
`gh run view 46235577425 --log-failed`로 실제 실패 원인을 찾아 고친다(GoTrueClient 경고는 무시). main에서도 실패하는 기존 문제면 고치지 말고 근거와 함께 보고.

## 마무리
로컬 테스트·빌드 → 비밀값 검사 → 같은 브랜치에 일반 push(강제 push 금지, 사용자 승인 2026-11-29 받음) → `gh pr checks 61` 전부 통과 → `orca orchestration worker_done`. **PR을 main에 합치지 않는다.**
