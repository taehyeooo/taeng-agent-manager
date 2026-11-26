# 쉽앤핑 T37 검증 — 디자인 QA 3차 PR 교차 검수 (다른 Codex 세션)

너는 검증 에이전트(Codex, 구현한 세션과 다른 세션)다. **고치지 않는다. 지적만 한다.** 커밋·push·머지·PR 댓글 금지.
대상: PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/34 (브랜치 `design/T37-ui-ux-qa3`), 지시문 `prompts/tasks/T37.md`, QA 기록 `docs/design/qa/2026-11-26-qa3.md`.
명령은 경로를 그대로 하나씩(셸 변수·명령 치환·인터프리터 한 줄 실행 금지), 파일은 Read 도구로. 테스트 재실행 없이 CI(docs·secrets·web 통과) 근거.

## 볼 것
1. 기능·보안 동작이 바뀌지 않았는지(문구·배치·위계·상태 표시·모션만 바꾸라는 지시) — 특히 휴대폰 승인(숫자 직접 입력·첫 오답 폐기·메일 링크 필요), 키 포함 요청문(키 한 줄·경고·복사 실패 가림), 계정 존재 비노출, 탈퇴·재인증 흐름.
2. 쉽앤핑 토큰 외 새 하드코딩 색, `dangerouslySetInnerHTML`, 공용 표시 함수 우회가 없는지.
3. after 캡처 몇 장(승인 화면·연결 화면·키 교체) 직접 열어 한글 줄바꿈·390px 넘침·버튼 위계·대비.
4. 테스트가 바뀐 문구·상태를 실제로 단언하는지.
## 보고 (한국어, 짧게)
판정 tests/review/security pass·fail · 높음·중간 지적만(파일:줄).
