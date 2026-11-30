# 쉽앤핑 T70 검수 — PR #68 프로세스 식별값 (Codex 교차 검수, 수정 금지)

너는 검수 에이전트(Codex)다. 구현은 Claude. 지적만 한다. PR: https://github.com/ship-and-ping/ship-and-ping-backend/pull/68 (d07daef). 셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 파일은 Read 도구로. CI `gh pr checks 68`. 로컬 Docker·cargo 금지. PR 댓글 금지.
배경: T67 부분 멈춤 CPU 근거는 oldest_in_flight_ms 증가로 같은 프로세스를 추정했는데 요청 교체·유휴와 재시작을 구분 못 했다. T70은 resources.process_started_at(epoch 초 정수)을 추가하고 flow_stalls_for 연속성에서 앞뒤 표본 모두 값이 있으면 같음=같은 프로세스, 다름=재시작, 아니면 기존 oldest 추정.
1. supabase/migrations/20261130000200_process_identity.sql: clean_resources 검증(1000000000~4102444800 정수), flow_stalls_for 재정의가 최신 main 정의(006503 + 000100 변경)를 그대로 보존하고 연속성 부분만 바꿨는지 줄 단위 대조. signals_for·evaluation_signals 뷰 영향.
2. 반례: 식별값이 한쪽만 있음(구형↔신형 배포 전환), 같은 초에 재시작, 시계 어긋남(process_started_at이 sampled_at보다 미래), 값은 같은데 oldest가 크게 줄어듦(정상 요청 교체 — 이제 CPU 근거 사용), 식별값 변경 — 재시작으로 제외. 거짓 경보·거짓 음성.
3. worker/src/telemetry.rs:149, web/src/server-prompt.ts:13, examples connect.txt: 연결 요청문이 언어별로 그 값을 정확히 보내게 안내하는지, 기존 앱(값 미전송)에 영향 없는지.
4. 운영 적용: 운영 최신 20261130000100 다음. T72(PR #69)가 000300으로 saturation_recovery_version만 재정의 — 둘의 적용 순서 독립성.
5. scripts/t10-scenario.mjs 기대 문구 완화가 검사 의미를 잃지 않는지.
보고: `orca orchestration worker_done` — 결론(높음 없으면 통과), 지적(심각도·파일:줄·재현), CI.
