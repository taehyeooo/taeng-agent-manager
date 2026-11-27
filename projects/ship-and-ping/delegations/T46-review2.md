# 쉽앤핑 T46 재검수 — PR #44 기능별 평소 범위(p95) 느림 기준 (Codex 다른 세션, 코드 수정 금지)

PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/44 (브랜치 fix/T46-p95-baseline), 지시문 `prompts/tasks/T46.md`. Windows라 cargo 불가 — Rust·DB는 `gh pr checks 44`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. **오늘 밤 운영 반영 후 실제 부하 시험에 쓰인다 — 오탐·미탐 위험에 집중.**

## 재검수 (2차, 좁게)
1차 지적 5건(구간 상한 오탐 600→750ms, 절대 상한 미탐 성공 p50, 첫 부하가 평소 범위 오염, 10분 창 버킷 경계 희석, 해결 깜빡임·기타 묶음)이 6010e50에서 고쳐졌는지 검수 보고의 숫자로 재현 확인. 새 회귀, evaluate_all 시간(보고: 첫 2.2초·이후 0.16초), **운영 반영 순간 트루바 사용자 기준 1초(places·trips·bookmarks, 부하 시험 중) 기능의 판정이 깨지지 않는지**. `gh pr checks 44`.

## 보고
worker_done: 결론(통과/미통과), 남은 지적, 배포 순서. PR 댓글 금지.
