# 쉽앤핑 T25 검증 — Cloudflare 배포 준비 PR 교차 검수 (구현은 Codex)

너는 검증 에이전트다. **고치지 않는다. 지적만 한다.** 커밋·push·머지·PR 댓글 금지. 실제 배포·로그인 금지.
대상: PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/21 (브랜치 `chore/T25-deploy-prep`). 지시문 `prompts/tasks/T25.md`.
명령 규칙: 셸 변수·명령 치환·heredoc·인터프리터 한 줄 실행·`>` 리다이렉트 금지. 읽기는 Read, 검색은 Grep. CI 결과 근거.

## 할 일
1. `/reviewflow:review` 4관점.
2. 보안: 배포 워크플로가 수동 실행만인지(push·pull_request 트리거 없음), 액션 SHA 고정, `permissions` 최소, 비밀이 이름으로만 쓰이고 로그에 출력되지 않는지, 포크 PR에서 비밀 접근 불가, API 토큰 최소 권한 안내가 맞는지. `_headers` CSP가 실제 필요한 주소(Supabase·Worker·이미지)만 허용하고 앱이 깨지지 않는지(인라인 스크립트·스타일 사용 여부 대조), frame-ancestors·Referrer-Policy·Permissions-Policy.
3. 정확성: wrangler 운영 환경(Cron 매분 evaluate·하루 cleanup, 무료 플랜 한도), 필요한 비밀 이름 목록이 `worker/src`가 실제로 읽는 이름과 일치하는지, Pages `_redirects` SPA 라우팅(`/login`·`/reset-password`·`/account`·`/apps/*`), 웹 환경 변수 이름.
4. `docs/deploy.md`: 순서가 실제로 따라 할 수 있는지(사람 단계 표시), Supabase Site URL·리디렉트·메일 양식·Resend 테스트 발신 한계, 롤백, C5 실측 방법. 계정 ID·키·이메일 같은 개인정보가 없는지.
## 보고 (마지막 메시지, 한국어)
판정 tests/review/security pass·fail · 심각도 순 지적(파일:줄) · 배포 전에 사람이 할 일 목록 확인.
