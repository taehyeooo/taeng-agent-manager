# 쉽앤핑 T39 검증 — 읽기 점검 + 45개 UI 패턴 (다른 Codex 세션)

너는 검증 에이전트(Codex, 구현과 다른 세션)다. **고치지 않는다. 지적만 한다.** 커밋·push·머지·PR 댓글 금지. 테스트 재실행 없이 CI 근거.
대상: PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/36, 지시문 `prompts/tasks/T39.md`, 기록 `docs/design/qa/2026-11-26-ui-patterns.md`·`2026-11-27-readability.md`(있으면).
명령은 경로를 그대로 하나씩(셸 변수·명령 치환·인터프리터 한 줄 실행 금지), 파일은 Read 도구로.

## 볼 것 (짧게)
1. 기능·보안 동작 불변(휴대폰 승인 숫자 규칙, 키 포함 요청문·경고·복사 실패 가림, 계정 존재 비노출, 기능 이름 적용, 공용 표시 함수, `dangerouslySetInnerHTML` 금지).
2. 원문 규칙 준수: 행동 가까운 곳 피드백(같은 내용 토스트 중복 없음), 성공 표시는 실제 성공 뒤, 실패 시 입력 유지, 모션 짧게·reduced-motion, 새 기능·구조 변경은 제안으로만.
3. 쉽앤핑 토큰 외 색, 한글 줄바꿈, 390px, 키보드·초점, 대비.
4. 테스트가 새 상태(로딩 버튼·성공 체크 등)를 실제로 단언하는지.
## 보고 (한국어, 짧게)
판정 tests/review/security pass·fail · 높음·중간 지적만(파일:줄).
