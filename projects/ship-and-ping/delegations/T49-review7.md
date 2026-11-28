# 쉽앤핑 T49 7차 재검수 — PR #46 홈 화면 앱 + 웹 푸시 (Codex 다른 세션, 코드 수정 금지)

PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/46 (브랜치 feat/T49-pwa-push, T46 위), 지시문 `prompts/tasks/T49.md`. Windows라 cargo 불가 — Rust·DB는 `gh pr checks 46`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹은 로컬 실행해 확인.

## 재검수 (7차 — 세션 결합 설계)
매니저 결정: 구독을 로그인 세션(JWT session_id)에 묶고, 발송 대상 조회·발송 직전에 auth.sessions에 세션이 남아 있을 때만 보냄(로그아웃=세션 삭제=발송 중단). 4a0d3dc에서 이 설계가 맞게 구현됐는지, 6차 지적(정리 실패 후 로그아웃해도 이전 회원 새 알림 노출)이 서버에서 구조적으로 막히는지, 토큰 갱신 후 정상 수신, 기존 session_id 없는 행 처리, auth.sessions 접근 권한(service_role 전용 security definer), 새 회귀. 수용된 한계(공급자가 이미 접수한 푸시)는 지적 금지. `gh pr checks 46`.

## 보고
worker_done: 결론(통과/미통과), 남은 지적, 배포 순서. PR 댓글 금지.
