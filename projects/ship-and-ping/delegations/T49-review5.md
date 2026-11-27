# 쉽앤핑 T49 5차 재검수 — PR #46 홈 화면 앱 + 웹 푸시 (Codex 다른 세션, 코드 수정 금지)

PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/46 (브랜치 feat/T49-pwa-push, T46 위), 지시문 `prompts/tasks/T49.md`. Windows라 cargo 불가 — Rust·DB는 `gh pr checks 46`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹은 로컬 실행해 확인.

## 재검수 (5차, 좁게)
4차 지적(계정 전환 시 정리 먼저·중단 시 다음 실행에서 재시도 — web/src/data.ts, 푸시 보내기 직전 구독 존재·소유자 재확인 — worker/src/notify/delivery.rs, docs/deploy.md 48행)이 e9f9f7f에서 고쳐졌는지와 새 회귀만. 공급자가 이미 접수한 푸시의 지연 표시는 수용된 한계(지적하지 말 것). `gh pr checks 46`.

## 보고
worker_done: 결론(통과/미통과), 남은 지적, 배포 순서. PR 댓글 금지.
