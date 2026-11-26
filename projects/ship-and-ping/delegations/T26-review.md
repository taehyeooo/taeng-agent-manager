# 쉽앤핑 T26 검증 — 비밀번호 변경 재인증·웹 후속 PR 교차 검수 (구현은 Codex)

너는 검증 에이전트다. **고치지 않는다. 지적만 한다.** 커밋·push·머지·PR 댓글 금지.
대상: PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/24 (브랜치 `fix/T26-web-followups`). 지시문 `prompts/tasks/T26.md`.
명령 규칙: 셸 변수·명령 치환·heredoc·인터프리터 한 줄 실행·`>` 리다이렉트 금지. 읽기는 Read, 검색은 Grep. CI(4개 통과) 근거.

## 할 일
1. `/reviewflow:review` 4관점.
2. 보안: 재인증 흐름(`reauthenticate()` → 번호 입력 → `updateUser({password, nonce})`)에서 비밀번호·번호가 상태·저장소·로그·URL에 남지 않는지, 번호 재전송 남용 방지, 틀린 번호·만료 처리, 재인증이 필요 없는 경우(최근 로그인) 흐름 유지, 링크로만 가입한 회원의 '비밀번호 만들기'. 탈퇴 401은 `refreshSession` 확인 후에만 "이미 끝났을 수 있어요" — 다른 경우 오안내 없는지. 429 처리.
3. 메일 양식 `supabase/templates/reauthentication.html`: `{{ .Token }}`만, 버튼 없음, 기존 세 양식과 같은 디자인·줄바꿈, 개인정보 없음.
4. 접근성·디자인(칸 아래 오류, aria-busy, 초점), 계정 존재 비노출 원칙 유지.
5. main 최신(T25 병합, data.ts 한 줄)과 겹침이 없는지.
## 보고 (마지막 메시지, 한국어)
판정 tests/review/security pass·fail · 심각도 순 지적(파일:줄) · 운영 설정(Secure password change 켜기 등) 의견.
