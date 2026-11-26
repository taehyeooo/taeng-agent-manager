# 쉽앤핑 T21 검증 — 앱 설정·내 계정·회원 탈퇴 PR 교차 검수 (구현은 Codex)

너는 검증 에이전트다. **코드를 고치지 않는다. 지적만 한다.** 커밋·push·머지·PR 댓글 금지.

대상: PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/19 (브랜치 `feat/T21-settings-account`)
기준: 기능명세서 1장 권한(회원 탈퇴 본인만)·키 재발급/폐기, 3장 S10·S11, 6.0, 10장 C13·C14, `docs/monitoring-service-ux.md` S10·S11·4장 상태 표, `docs/design-system.md`(확인 입력 규칙), 지시문 `prompts/tasks/T21.md`

## 명령 규칙
셸 변수·명령 치환·heredoc·인터프리터 한 줄 실행·`>` 리다이렉트 금지. 경로를 그대로, 읽기는 Read, 검색은 Grep. 테스트는 다시 돌리지 않고 CI 결과(database·docs·examples·secrets·web·worker 통과)를 근거로. 막히면 `orca orchestration ask`.

## 할 일
1. `/reviewflow:review`로 PR 리뷰(정확성·테스트·보안·프로젝트 규칙, 재확인).
2. **보안 최우선 — 회원 탈퇴 경로** (`worker/src/account.rs`, `worker/src/endpoint.rs`):
   - 세션 JWT 검증 방식(서명·만료·발급자 확인을 Supabase에 맡기는지), 세션 사용자 ≠ 대상이면 거부, 다른 회원 ID를 본문·주소로 넣을 수 없는지.
   - 서버 비밀 키가 코드·로그·응답·오류 메시지에 나오지 않는지, CORS·메서드 제한, 요청 크기, 남용(반복 호출) 대책.
   - 삭제 순서와 멱등성: 중간 실패 후 다시 호출하면 남은 것부터, Auth 사용자 삭제는 데이터 삭제 뒤, Vault 비밀(슬랙 webhook) 정리, 키 즉시 401.
   - Rust 테스트가 위 경우를 실제로 덮는지(본인 아님 거부·재시도·실패 응답) — 없으면 지적.
3. 새 마이그레이션 `supabase/migrations/20261126100000_revoke_app_key.sql`: 본인 앱만, search_path='', revoke/grant, 운영(이미 20261126000000까지 적용)에 그대로 적용해도 안전한지.
4. 웹 `web/src/AppSettings.tsx`·`Account.tsx`·`data.ts`: 확인 입력(앱 이름·이메일 정확히 같을 때만, 비어서 시작, 진행·실패 때 잠금 유지), 상태(진행·실패·재시도·완료 띠), 키 접두만 표시, 공용 표시 함수만, `dangerouslySetInnerHTML` 없음, 설정 화면엔 양 없음, 쉽앤핑 토큰만, 390px·키보드·초점.
5. `docs/verification/2026-11-26-T10.md`의 C13·C14 '통과'가 `scripts/t10-scenario.mjs` 단언과 맞는지 표본 확인.

## 보고 (마지막 메시지, 한국어)
판정 tests/review/security pass·fail · 심각도 순 지적(파일:줄) · 마이그레이션 운영 적용 의견 · C13·C14 근거 확인.
