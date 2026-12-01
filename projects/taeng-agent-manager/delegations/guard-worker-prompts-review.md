# 가드 개선 PR #24 검증 (교차 검증 — 구현은 Codex)

너는 검증 에이전트다. **코드를 고치지 않는다. 지적만 한다.** 커밋·push·머지·PR 댓글 금지.

대상: https://github.com/taehyeooo/taeng-agent-manager/pull/24 (브랜치 `fix/guard-worker-readonly`)
지시문: `/Users/gimtaehyeong/orca/workspaces/taeng-agent-manager/쉽엔핑-대장-에이전트/projects/taeng-agent-manager/delegations/guard-worker-prompts.md` (Read로 읽기)

## 명령 규칙 (어기면 사람 확인 창에 멈춘다)
셸 변수·명령 치환·heredoc·인터프리터(python·awk 등) 실행·`>` 리다이렉트 금지. 경로를 그대로 써서 하나씩, 읽기는 Read, 검색은 Grep. 꼭 필요하면 `orca orchestration ask`로 매니저에게 물어라. 단위 테스트는 `python -m unittest discover -s tests` 그대로 한 번만 실행 가능(확인이 뜨면 실행하지 말고 CI 결과를 근거로).

## 할 일
1. `/reviewflow:review`로 PR 리뷰(정확성·테스트·보안·프로젝트 규칙, 재확인).
2. 이 PR은 **보안 장치(가드)를 느슨하게 하는 변경**이다. 특히 적대적으로 본다:
   - 리터럴 변수 치환: 값에 `$`·백틱·`$(`·글롭·`;`·줄바꿈이 섞이거나, 같은 이름 재대입, `export`, 명령 앞 접두(`FOO=1 cmd`), 배열, `${X:-…}` 같은 확장으로 위험 명령을 숨길 수 있는지
   - awk 허용: `system(`, `getline`, `print >`, `|`, `-f 스크립트`, `-v`, `ENVIRON`, BEGIN 블록 등으로 쓰기·실행이 가능한지
   - ui-ux-pro-max search.py 고정 허용: 경로·버전·해시 고정 방식, 쓰기 옵션 차단, 심볼릭 링크·`..` 경로 우회
   - Orca 워커 판별: 어떤 환경 변수로 판별하는지, 위조로 매니저 세션이 워커처럼 '차단'되거나 반대로 워커가 확인을 건너뛸 수 있는지(차단 쪽이 더 엄격해야 함)
   - 금지·승인 관문·사용자 폴더(`~/.config/agent-manager`) 보호·승인 기록 판정이 그대로인지
   - 바뀐 기존 테스트 기대값이 있으면 하나하나 정당한지
3. AGENTS.md 변경이 사실과 맞는지.

## 보고 (마지막 메시지, 한국어)
- 판정: tests pass/fail, review pass/fail, security pass/fail
- 우회 가능 여부 표(시도한 입력 → 결과)
- 심각도 순 지적(파일:줄, 무엇·왜)
