# 쉽앤핑 T49 검수 — PR #46 홈 화면 앱 + 웹 푸시 (Codex 다른 세션, 코드 수정 금지)

PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/46 (브랜치 feat/T49-pwa-push, T46 위), 지시문 `prompts/tasks/T49.md`. Windows라 cargo 불가 — Rust·DB는 `gh pr checks 46`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹은 로컬 실행해 확인.

## 볼 것 (보안 중점)
1. **푸시 암호화·서명**: RFC 8291 aes128gcm 구현이 표준 테스트 벡터와 일치, VAPID JWT(ES256, aud=엔드포인트 origin, exp≤24h, sub), 키 파싱·비교, 난수 출처, 키가 로그·오류·응답에 새지 않음.
2. **구독 보안**: push_subscriptions RLS(본인만), endpoint https·허용 길이·**SSRF 방지**(Worker가 임의 내부 주소로 요청하지 않게 — 알려진 푸시 서비스 도메인 허용 목록 또는 사설 IP 차단), 남의 구독 삭제·도용 불가, 410/404 삭제, 실패 누적 처리.
3. 알림 생성: evaluate_all의 push 채널 추가가 T46 판정을 바꾸지 않음, 메일 대비용 동작 유지, 구독 없으면 push 행 없음.
4. PWA: manifest·아이콘·iOS 메타, sw.js 범위·캐시(로그인·API·배포 갱신 안 깨짐), notificationclick이 우리 출처 URL만 열기(오픈 리다이렉트 금지), pages-headers CSP·no-cache.
5. 화면: 아이폰 안내(iOS 16.4+, 홈 화면 앱에서만), 권한 요청은 탭에서만, 거부 시 안내, 시험 푸시.
6. `scripts/generate-vapid.mjs`가 의존성 없이 키를 화면에만 출력하고 파일로 저장·전송하지 않음, `docs/deploy.md` 안내 정확, 비밀값 커밋 없음.

## 보고
worker_done: 결론(통과/미통과), 지적(심각도·파일:줄·재현), 배포 순서. PR 댓글 금지.
