# 쉽앤핑 T68 통합 검수 — 초안 PR #65 (a088c44) (Codex 교차 검수, 코드 수정 금지)

너는 검수 에이전트(Codex)다. 통합은 Claude가 했다. **지적만** 한다. PR: https://github.com/ship-and-ping/ship-and-ping-backend/pull/65 (integrate/T68-on-T67 = T68 PR #64 + T67 PR #63 f78f22f 병합). 셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 파일은 Read 도구로. CI는 `gh pr checks 65`. 로컬 Docker·cargo는 돌리지 말고 CI를 본다. PR 댓글 금지. T67·T68 각자의 로직은 이미 따로 검수됐으니 **합친 결과의 의미 충돌**만 본다.
1. supabase/migrations/20261130000100_external_probes.sql의 evaluate_app(약 344-360줄)이 006503 최종 정의의 과부하 전용 회복(saturation_recovery_version), 트래픽 감소 예외에서 saturation 제외, saturation 해결 허용을 빠짐없이 보존하는지 — 006503의 evaluate_app과 줄 단위로 비교해 누락·차이를 적어라.
2. 000100이 006503의 급감 판정 함수(flow_stalls_for 등)를 재정의하지 않는지, signals_for 이름 변경 순서와 private.evaluation_signals 뷰 재생성이 006503 → 000100 순서 적용에서 맞는지.
3. web/src/Monitor.tsx:610 문구 판단 순서, monitor-data.ts 필드 병합이 두 기능 모두 동작하는지.
4. supabase/tests/external_partial_stall.sql이 의미 있는 단언인지.
5. evaluate_production_load 8초 초과가 한 번 났다가 재실행 통과 — 통합으로 판정 시간이 늘었는지 CI 수치로 판단.
## 보고
`orca orchestration worker_done`: 결론(높음 없으면 통과), 지적(심각도·파일:줄·재현), CI.
