# 쉽앤핑 T49 재검수 — PR #46 홈 화면 앱 + 웹 푸시 (Codex 다른 세션, 코드 수정 금지)

PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/46 (브랜치 feat/T49-pwa-push, T46 위), 지시문 `prompts/tasks/T49.md`. Windows라 cargo 불가 — Rust·DB는 `gh pr checks 46`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹은 로컬 실행해 확인.

## 재검수 (2차, 좁게 — 보안 중심)
1차 지적 4건(공유 기기 계정 전환 시 이전 회원 알림 노출·구독 이전, T46 최신 반영, 계정당 구독 상한·메일 우선·푸시 시간 제한, VAPID 키 교체 시 재구독)이 872e1d5에서 고쳐졌는지와 새 회귀. 특히 구독 이전 RPC가 **본인 세션만** 허용하는지(남의 endpoint를 알아도 가로챌 수 없는지), 로그아웃 실패 시 처리. main(T46) 병합 후 evaluate_all이 운영 T46 정의 + push 채널만 다른지. `gh pr checks 46`.

## 보고
worker_done: 결론(통과/미통과), 남은 지적, 배포 순서. PR 댓글 금지.
