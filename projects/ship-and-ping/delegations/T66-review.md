# 쉽앤핑 T66 검수 — PR #62 서버 연결 요청문 빈틈 (Codex 다른 세션, 코드 수정 금지)

너는 검수 에이전트(Codex)다. **지적만** 한다. PR: https://github.com/ship-and-ping/ship-and-ping-backend/pull/62. 셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 파일은 Read 도구로. CI는 `gh pr checks 62`.
요청문(web/src/server-prompt.ts)에 추가된 규칙(재시도 4회, 표본 60·기록 100배치 상한과 폐기 집계, SSE·WebSocket·롱폴링 제외)을 본다.
1. 요청문만 받은 AI가 모호하지 않게 구현할 수 있나(무엇을 집계·어디서 버리는지, 장기 연결을 어떻게 판별하는지).
2. 판정 로직(supabase/migrations의 flow_stalls_for·ingest_batch, 90초 지연 허용, 매분 표본)과 숫자가 맞나: 4회 재시도의 총 대기가 표본 시각 보존·90초 허용과 충돌하지 않는지, 장기 연결 제외가 완료 수 집계(request_flow_seconds)와 어긋나지 않는지(장기 연결의 요청 기록 자체는 계속 보내나?).
3. 최초·추가 요청문 일관성, 비밀값·키 노출 문구 없음, 길이 증가 최소.
## 보고
`orca orchestration worker_done`: 결론(높음 없으면 통과), 지적(심각도·파일:줄·이유). PR 댓글 금지.
