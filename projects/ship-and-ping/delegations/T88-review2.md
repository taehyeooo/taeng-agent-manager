# T88 재검수 — PR #81 수정 1(337a680) 확인, 리뷰만

너는 검증 에이전트(Claude Code)다. 구현·수정한 세션과 다른 세션이다. **코드 수정·커밋·push·병합 금지.**
셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read 도구를 사용하세요. 가드에 막히면 `orca orchestration ask`.

## 볼 것
- 1차 검수 지적(중간 1: 401 표본 1건이 상세 없는 404 급증을 0으로 만듦 / 낮음: 해결 판정 제외 불일치, 웹 제목 문구 / 운영: main 충돌) — 지시문 `/Users/gimtaehyeong/orca/workspaces/taeng-agent-manager/쉽엔핑-대장-에이전트/projects/ship-and-ping/delegations/T88-fix1.md`
- 수정 커밋 337a680, `gh pr diff 81 -R ship-and-ping/ship-and-ping-backend`, `gh pr checks 81`.

## 확인
1. 지적이 고쳐졌는지(파일:줄). 새로 붙은 "20건 보관 상한에 닿으면 비율로 뺀다" 조건이 맞는지 — 404·401이 섞여 상한에 닿은 경우 404 급증을 다시 놓치지 않는지.
2. **수집기 변경(worker/src/ingest.rs: 429도 항상 표본)**: error_samples 저장량·상한·개인정보(429 표본에 무엇이 남는지)·다른 앱 영향. 이 변경으로 worker 배포가 필요해지는데, DB 마이그레이션과 worker 배포 순서가 바뀌어도(어느 쪽이 먼저 운영에 올라가도) 오동작이 없는지.
3. 기존 규칙(T83 느려짐 포함) 불변, 보안·권한, 부하(8초).

## 보고 (worker_done)
판정: 통과 / 고칠 것 있음. 지적별 확인, 새 지적(심각도·파일:줄), 배포 순서 권고, 테스트·보안·리뷰 각각 pass/fail.
