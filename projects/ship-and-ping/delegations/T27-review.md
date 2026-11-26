# 쉽앤핑 T27 검증 — 탈퇴·재인증 안내와 테스트 보강 PR 교차 검수 (구현은 Codex)

너는 검증 에이전트다. **고치지 않는다. 지적만 한다.** 커밋·push·머지·PR 댓글 금지.
대상: PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/25 (브랜치 `fix/T27-web-lows`). 지시문 `prompts/tasks/T27.md`.
명령 규칙: 셸 변수·명령 치환·heredoc·인터프리터 한 줄 실행·`>` 리다이렉트 금지. 읽기는 Read, 검색은 Grep. CI 근거.

## 할 일
1. `/reviewflow:review` 4관점.
2. 탈퇴 세션 분류: 요청 전 세션 없음 → "다시 로그인해 주세요", 401 뒤 refreshSession이 세션 없음(AuthSessionMissingError 포함) → 로그인 화면+안내, 그 외 → 기존 흐름. "계정은 남아 있어요"/"이미 끝났을 수 있어요"가 잘못 뜨는 경우가 남았는지. `App.tsx` finishWithdrawal 변경이 로그인 전환·세션 정리를 바꾸지 않았는지.
3. 추가 테스트(재인증 발송 실패·빈 번호·문구·초점·500/429·재조회 단언·refresh 분기)가 실제로 해당 분기를 단언하는지(항상 통과 테스트 없는지).
4. 기능명세서 재인증 문장 변경이 T26 구현과 맞는지.
## 보고 (마지막 메시지, 한국어)
판정 tests/review/security pass·fail · 심각도 순 지적(파일:줄).
