# 쉽앤핑 T49 8차 재검수 — PR #46 홈 화면 앱 + 웹 푸시 (Codex 다른 세션, 코드 수정 금지)

PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/46 (브랜치 feat/T49-pwa-push, T46 위), 지시문 `prompts/tasks/T49.md`. Windows라 cargo 불가 — Rust·DB는 `gh pr checks 46`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹은 로컬 실행해 확인.

## 재검수 (8차, 좁게)
7차 지적 2건(서버 세션 폐기 성공을 확인한 뒤에만 로컬 로그아웃·실패 시 다시 시도 안내, 탈퇴도 같은 원칙 / 켜짐 표시는 실제 발송 가능한 구독만)이 94b3530에서 해결됐는지와 새 회귀만. 세션 결합 설계와 수용된 한계(공급자가 이미 접수한 푸시)는 지적 금지. 실제 노출 가능성이 있는 것만 높음/중간. `gh pr checks 46`.

## 보고
worker_done: 결론(통과/미통과), 남은 지적, 배포 순서. PR 댓글 금지.
