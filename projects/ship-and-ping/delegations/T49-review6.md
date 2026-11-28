# 쉽앤핑 T49 6차 재검수 — PR #46 홈 화면 앱 + 웹 푸시 (Codex 다른 세션, 코드 수정 금지)

PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/46 (브랜치 feat/T49-pwa-push, T46 위), 지시문 `prompts/tasks/T49.md`. Windows라 cargo 불가 — Rust·DB는 `gh pr checks 46`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹은 로컬 실행해 확인.

## 재검수 (6차, 좁게)
5차 지적 2건(여러 탭 계정 전환 정리 겹침 → Web Locks 직렬화와 이전 회원 소유일 때만 정리, 정리 실패 후 [푸시 켜기]가 남은 정리부터 재시도)이 38cec70에서 고쳐졌는지, T51 병합(28bc3e5) 후 메일 버전 표시와 발송 직전 소유권 확인이 함께 유지되는지만. 공급자가 이미 접수한 푸시의 지연 표시는 수용된 한계(지적 금지). 새로운 드문 경합은 실제 노출 가능성이 있을 때만 높음/중간으로. `gh pr checks 46`.

## 보고
worker_done: 결론(통과/미통과), 남은 지적, 배포 순서. PR 댓글 금지.
