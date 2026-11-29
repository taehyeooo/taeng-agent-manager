# 쉽앤핑 T66 보완 — PR #62 검수 지적 3건 문구 (같은 브랜치, 머지 금지)

너는 작업 에이전트(Codex)다. 브랜치 `fix/T66-prompt-gaps`(PR #62)를 이어서 고친다. 셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read·Write 도구를 사용하세요. 맡은 파일: web/src/server-prompt.ts, web/src/server.test.tsx, 스냅샷. 문체는 기존(반말 지시문, 짧게), 길이 증가 최소.

1. 중간(server-prompt.ts:9) 재시도: 측정 후 90초가 지나면 서버 표본은 재시도하지 말고 버린 수로 집계(ingest_batch가 90초 넘은 resources_sampled_at을 NULL로 만듦 — supabase/migrations/20261129006400_stall_evidence.sql:44). Retry-After가 남은 시간보다 길면 표본은 버린다. 일반 기록 배치는 기존 4회 규칙.
2. 중간(:11) 장기 연결 판별 기준을 짧게: 응답 Content-Type text/event-stream, WebSocket Upgrade 요청, 롱폴링으로 표시한 라우트. 처리 중 표에서만 빼고 요청 완료 기록은 계속 보낸다고 명시.
3. 낮음(:9) 폐기 집계 단위: 버린 배치 수와 기록 건수를 둘 다 센다.

테스트 단언 먼저(실패 확인) → 수정 → 웹 테스트·빌드 → 비밀값 검사 → 같은 브랜치 일반 push(강제 push 금지) → `gh pr checks 62` 통과 → `orca orchestration worker_done`. **PR을 main에 합치지 않는다.**
