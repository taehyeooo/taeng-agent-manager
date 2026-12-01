# T83 검수 — PR #78 (평소 기록 없는 기능도 느려짐 감지) 리뷰만, 코드 수정 금지

너는 검증 에이전트(Claude Code)다. 구현한 세션과 다른 세션이다. PR #78(branch fix/T83-no-baseline-slow)을 리뷰하고 지적만 한다. **코드 수정·커밋·push·병합 금지.**
셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read 도구를 사용하세요. 가드에 막히면 `orca orchestration ask`.

## 볼 것
- `gh pr view 78 -R ship-and-ping/ship-and-ping-backend`, `gh pr diff 78 -R ship-and-ping/ship-and-ping-backend`, `gh pr checks 78`.
- 바뀐 파일: `supabase/migrations/20261130010800_no_baseline_slow.sql`, `supabase/tests/no_baseline_slow.sql`, `supabase/tests/duration_accuracy.sql`(뷰에서 no_baseline 제외 3줄), `docs/adr/2026-11-30-no-baseline-slow.md`, 기능 명세.
- 이 마이그레이션이 덮어쓰는 함수의 직전 정의(가장 최근 마이그레이션들의 evaluate·first_slow_bucket·해결 판정)와 비교해 **기존 규칙 A·B·과부하·실패·해결 동작이 바뀌지 않았는지**.

## 관점 (reviewflow 4관점을 하위 에이전트 없이 직접)
1. 정확성: 임시 기준선이 결함 구간 기록으로 오염되지 않나(감지 대상 구간과 겹침), 재열림 방지가 진짜 재발도 막아 버리지 않나(새 버전에서 다시 느려지면?), 2초 문제 해결 판정이 닫히나, 동시성·NULL·표본 0건, 운영 적용 시 기존 열린 문제에 영향.
2. 테스트: 14개 테스트가 위 경우를 덮는지, 빠진 경우.
3. 보안: SECURITY DEFINER·search_path·권한(revoke/grant) 유지, RLS 우회 없음.
4. 규칙: ADR·명세와 구현 일치, 마이그레이션 하나로 운영 적용 가능(기존 마이그레이션 수정 없음).
5. 성능: evaluate 1분 주기 부하(기존 부하 테스트 8초 제한)에 새 조회가 무엇을 더하는지 — 인덱스 사용 여부.

## 보고 (worker_done)
판정: 통과 / 고칠 것 있음. 지적마다 심각도(높음/중간/낮음)·파일:줄·이유·고칠 방향. 테스트·보안·리뷰 각각 pass/fail.
