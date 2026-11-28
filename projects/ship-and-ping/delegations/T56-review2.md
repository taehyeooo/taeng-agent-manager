# 쉽앤핑 T56 재검수 — PR #50 (2d4d00a) MCP 서버 (Codex 다른 세션, 코드 수정 금지)

너는 검수 에이전트(Codex)다. **코드를 고치지 말고 지적만** 한다. PR: https://github.com/ship-and-ping/ship-and-ping-backend/pull/50 (브랜치 feat/T56-mcp). 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹·Worker JS는 로컬, Rust·DB는 `gh pr checks 50`.
이전 검수에서 나머지(키 해시·앱 단위 권한·만료·3개 한도·분당 60회·접근 기록 30일·읽기 전용 7개 도구)는 확인됐으니 **아래 수정분과 회귀만** 본다.

## 이전 지적 (재현으로 고쳐졌는지)
- [높음] mcp_read.sql:3 탭·공백·줄바꿈으로 나뉜 Bearer 자격증명이 가림 전 정리로 list_apps에 남던 문제 — 모든 MCP 텍스트 필드
- [높음] mcp.js:113·115 최신 규격 2026-07-28 server/discover·tools/list의 필수 ttlMs·cacheScope — 공식 스키마 검증, 이전 버전 협상 유지
- [중간] silent 사건(feature_id 없음) list_incidents 포함·get_incident 정상
- [중간] 최근 5분 조회 시 버킷 겹침 포함
- [중간] 도구 인자 오류를 result.isError로

## 보고
`orca orchestration worker_done`: 결론, 지적(심각도·파일:줄·재현), CI. PR 댓글 금지.
