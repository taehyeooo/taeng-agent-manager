# T88 검수 — PR #81 (4xx 급증 감지) 리뷰만, 코드 수정 금지

너는 검증 에이전트(Claude Code)다. 구현한 세션과 다른 세션이다. **코드 수정·커밋·push·병합 금지.**
셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read 도구를 사용하세요. 가드에 막히면 `orca orchestration ask`.

## 볼 것
- `gh pr view 81 -R ship-and-ping/ship-and-ping-backend`, `gh pr diff 81`, `gh pr checks 81`.
- 지시문: `/Users/gimtaehyeong/orca/workspaces/taeng-agent-manager/쉽엔핑-대장-에이전트/projects/ship-and-ping/delegations/T88.md`
- 마이그레이션 `supabase/migrations/20261130011000_client_error_surge.sql`이 덮어쓰는 함수의 직전 정의(특히 T83의 `20261130010800_no_baseline_slow.sql`이 바꾼 signals_for·first_slow_bucket과 겹치지 않는지 — 같은 함수를 다시 rename/덮어쓰면 T83 동작이 사라질 수 있음).

## 관점
1. 정확성: 4xx 급증 기준(5건·max(50%, 평소×2), 401·403·429 제외 추정, 평소 기록 없는 기능 80%)이 정상 404 많은 기능에서 오경보를 내지 않는지, 해결 판정(새 버전이 여전히 4xx면 해결 안 함)이 영원히 안 닫히는 경우는 없는지, T83 규칙과 충돌·덮어쓰기 없음.
2. 테스트: 가~바 케이스, 기존 규칙 테스트 유지.
3. 보안: SECURITY·search_path·권한 유지.
4. 성능: 1분 주기 부하(8초) — error_samples 조회 비용, 인덱스.
5. 운영 적용: 마이그레이션 하나로 적용 가능, 기존 열린 문제 영향.

## 보고 (worker_done)
판정: 통과 / 고칠 것 있음. 지적(심각도·파일:줄·이유·방향), 테스트·보안·리뷰 각각 pass/fail.
