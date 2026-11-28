# 쉽앤핑 T52 재검수 — PR #48 AI 요청문 부하·동시 장애 맥락 (Codex 다른 세션, 코드 수정 금지)

PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/48 (브랜치 fix/T52-issue-prompt-context), 지시문 `prompts/tasks/T52.md`. Windows라 cargo 불가 — Rust·DB는 `gh pr checks 48`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로.

## 재검수 (2차, 좁게)
1차 지적 3건(사건 요청률에 사건 전 트래픽 합산, 첫 느림을 감지 규칙과 다른 창·상한으로 선택, 동시 장애 기능 5xx를 0건으로 표시)과 7일 집계 성능(보고: 4만 행 약 60ms)이 1d18643에서 해결됐는지와 새 회귀만. `gh pr checks 48`.

## 보고
worker_done: 결론(통과/미통과), 남은 지적. PR 댓글 금지.
