# 쉽앤핑 T49 9차 재검수 — PR #46 홈 화면 앱 + 웹 푸시 (Codex 다른 세션, 코드 수정 금지)

PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/46 (브랜치 feat/T49-pwa-push, T46 위), 지시문 `prompts/tasks/T49.md`. Windows라 cargo 불가 — Rust·DB는 `gh pr checks 46`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹은 로컬 실행해 확인.

## 재검수 (9차, 좁게)
8차 지적(오프라인 강제 로그아웃 후 재연결 시 이전 회원 새 알림 노출)이 828b8a0에서 막혔는지: 강제 로그아웃 시 IndexedDB 잠금 → 서비스 워커가 잠금 상태 푸시를 앱 이름·기능·숫자 없이 일반 문구로만 표시, 다음 로그인 때 남은 구독 해제·잠금 해제, 확인 문구 정확성. 새 회귀만. 세션 결합 설계·수용된 한계는 지적 금지, 실제 노출 가능성이 있는 것만 높음/중간. `gh pr checks 46`.

## 보고
worker_done: 결론(통과/미통과), 남은 지적, 배포 순서. PR 댓글 금지.
