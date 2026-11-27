# 쉽앤핑 T45 재검수 — PR #43 걸린 시간 정확도 (Codex 다른 세션, 코드 수정 금지)

PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/43 (브랜치 fix/T45-duration-accuracy), 지시문 `prompts/tasks/T45.md`. Windows라 cargo 실행 불가 — Rust·DB는 `gh pr checks 43`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로.

## 재검수 (2차, 좁게)
1차 지적 2건(옛/새 hist 혼합 버킷 느림 오탐, 새 Worker가 옛 DB에 30칸을 보내 배치 거부)이 커밋 0154063까지에서 고쳐졌는지, 새로 생긴 회귀(Worker가 16칸을 항상 함께 보낼 때 저장량·중복 집계, 새 DB가 두 형식을 받을 때 이중 계산)가 없는지, PR 본문의 배포 순서·롤백 절차가 맞는지 확인. `gh pr checks 43`.

## 보고
worker_done: 결론(통과/미통과), 남은 지적, 배포 순서 확인. PR 댓글 금지.
