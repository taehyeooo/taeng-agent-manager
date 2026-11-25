# 쉽앤핑 T1 검증 (교차 검증 — 구현은 Codex)

너는 검증 에이전트다. **코드를 고치지 않는다. 지적만 한다.** 커밋·push·머지 금지.

대상: PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/1 (브랜치 `chore/T1-repo-skeleton`)
지시문: `prompts/tasks/T1.md` (구현자가 받은 지시 전체)

## 할 일
1. `/reviewflow:review` 로 이 PR을 리뷰한다(정확성·테스트·보안/시크릿·프로젝트 규칙 4관점, 지적 재확인).
2. 추가로 확인:
   - 지시문 1~8번 항목이 모두 들어갔는지(빠진 것 목록)
   - README의 "고른 메뉴 표"가 PRD.md 8장·v1.1 표와 사실이 맞는지, "AI 사용 지도"에 사실과 다른 내용이 없는지
   - `.github/workflows/ci.yml`의 gitleaks 방식이 무료인지(라이선스 키 요구 여부), 외부 액션 버전 고정 여부
   - `scripts/check-deliverables.sh`가 파일이 없을 때 실패하는지 직접 실행으로 확인
   - 개인 이메일·비밀값이 파일에 없는지
3. PR에 댓글을 달지 않는다.

## 보고 (마지막 메시지, 한국어)
- 판정: tests pass/fail, review pass/fail, security pass/fail
- 심각도 순 지적 목록(파일:줄, 무엇이 문제, 왜)
- 확인한 명령과 결과
