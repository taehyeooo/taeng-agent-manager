# 쉽앤핑 T49 3차 재검수 — PR #46 홈 화면 앱 + 웹 푸시 (Codex 다른 세션, 코드 수정 금지)

PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/46 (브랜치 feat/T49-pwa-push, T46 위), 지시문 `prompts/tasks/T49.md`. Windows라 cargo 불가 — Rust·DB는 `gh pr checks 46`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹은 로컬 실행해 확인.

## 재검수 (3차, 좁게 — 보안)
2차 지적 3건(계정 전환·구독 없는 로그아웃 때 이전 회원 알림 정리와 서비스 워커의 소유권 확인, 탈퇴 시 정리 실패와 상관없이 signOut, 세션 복원 이전 실패 시 다시 켜기 표시·재시도)이 34cc238에서 고쳐졌는지와 main(T48) 병합 후 회귀만. 서비스 워커가 알림 표시 전 확인하는 방식이 새 개인정보 노출(예: 알림 본문에 남의 앱 이름)을 만들지 않는지. `gh pr checks 46`.

## 보고
worker_done: 결론(통과/미통과), 남은 지적, 배포 순서. PR 댓글 금지.
