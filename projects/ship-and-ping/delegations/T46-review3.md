# 쉽앤핑 T46 3차 재검수 — PR #44 기능별 평소 범위(p95) 느림 기준 (Codex 다른 세션, 코드 수정 금지)

PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/44 (브랜치 fix/T46-p95-baseline), 지시문 `prompts/tasks/T46.md`. Windows라 cargo 불가 — Rust·DB는 `gh pr checks 44`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. **오늘 밤 운영 반영 후 실제 부하 시험에 쓰인다 — 오탐·미탐 위험에 집중.**

## 재검수 (3차, 좁게)
2차 지적(사용자 기준 1초 경계: 정확 초과 건수×2 >= 성공 건수, 동률이면 느림 / 10분 창 = 최근 두 5분 버킷, 희석 없음 / 트루바 1초 기능 판정 유지)이 04dd7df에서 맞게 고쳐졌는지와 새 회귀만. 운영 반영 순서(DB 00500 → Worker → 웹)와 반영 직후 평소 범위가 한꺼번에 생길 때 알림 폭주가 없는지. `gh pr checks 44`.

## 보고
worker_done: 결론(통과/미통과), 남은 지적. PR 댓글 금지.
