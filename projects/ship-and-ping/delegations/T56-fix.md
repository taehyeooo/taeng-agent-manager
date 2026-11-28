# 쉽앤핑 T56 수정 — PR #50 검수 미통과 (3f19154)

너는 Orca 작업 에이전트(Codex)다. 브랜치 `feat/T56-mcp`(PR #50)에서 고치고 push. **머지 금지.** Windows — Rust·DB는 CI(`gh pr checks 50`), 웹·Worker JS는 로컬.
명령은 경로를 그대로 하나씩(셸 변수·명령 치환·인터프리터 한 줄 실행 금지), 파일은 Read·Write(편집) 도구로. 지시문 원본: `prompts/tasks/T56.md`.

## 검수 지적 (각각 재현 테스트로 고정)
- [높음] supabase/migrations/20261128005601_mcp_read.sql:3 — 앱 이름에 탭으로 구분한 Bearer 자격증명이 있으면 ai_text가 가림 전에 탭을 지워 list_apps에 값이 남음 → 가림을 먼저, 정리는 나중(모든 MCP 텍스트 필드 공통). 공백·탭·줄바꿈 변형 테스트.
- [높음] worker/src/mcp.js:113·115 — 최신 규격(2026-07-28) server/discover·tools/list 응답에 필수 `ttlMs`·`cacheScope` 누락 → 공식 스키마대로 추가(https://modelcontextprotocol.io/specification/2026-07-28/server/utilities/caching), 이전 버전 협상도 유지. 공식 스키마로 응답 검증하는 테스트.
- [중간] 같은 SQL:43·110 — T54 silent 사건(feature_id 없음)이 열린 문제 수엔 집계되지만 list_incidents에서 빠지고 get_incident는 503 → silent 포함(기능 이름 '앱 전체').
- [중간] 같은 SQL:11 — 12:05에 최근 5분 조회 시 12:04 기록이 든 12:00 버킷 제외 → 버킷 겹침 포함, 시도 기록과 같은 기준.
- [중간] worker/src/mcp.js:123 — 도구 인자 범위 오류를 JSON-RPC -32602로 반환 → 규격대로 `result.isError: true`+설명(https://modelcontextprotocol.io/specification/2026-07-28/server/tools#error-handling).

## 끝나면
CI 통과 확인 후 `orca orchestration worker_done`.
