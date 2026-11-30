# 매니저 레포: `am redact` — 상태 파일에서 개인정보 문자열 가리기 (PR까지, 머지 금지)

너는 작업 에이전트(Claude Code)다. 이 레포(taeng-agent-manager, **공개 레포**)의 `am` CLI에 기능 하나를 추가한다.
셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read·Write·Edit 도구를 사용하세요(커밋 메시지는 Write로 파일에 쓰고 `git commit -F`). 가드에 막히면 `orca orchestration ask`. 테스트 먼저. 의존성 없음(표준 라이브러리만). 브랜치 `feat/am-redact`, 일반 push, PR(main) → worker_done. **병합 금지.**

## 왜
공개 레포의 `projects/ship-and-ping/project.json`(작업 제목·이벤트 기록·승인 ref)에 개인 이메일이 남아 있다. 규칙상 상태 파일은 직접 고치면 안 되고 `am` 명령으로만 바꿔야 하는데, 지금은 이미 기록된 글자를 고치는 명령이 없다.

## 만들 것
`python -m am redact <slug> <찾을 글자> [--mask "[가림]"] [--dry-run]`
- 그 프로젝트의 project.json 안 **모든 문자열 값**(작업 제목·note·이벤트 문장·승인 ref·note 등, 키 이름 제외)에서 정확히 일치하는 부분을 mask로 바꾼다. 대소문자 그대로 비교.
- `--dry-run`이면 바꿀 위치 수와 경로(JSON 경로)만 출력하고 쓰지 않는다. 실제 값을 출력하지 말 것(찾을 글자 자체도 로그·이벤트에 남기지 말 것 — 개인정보를 다시 기록하게 되므로).
- 바꾼 뒤 이벤트 하나를 남긴다: "개인정보 가림: N곳" (찾은 글자는 남기지 않음).
- 찾을 글자가 4자 미만이면 거절(실수로 넓게 지우는 것 방지). 0곳이면 아무것도 쓰지 않고 그렇게 알린다.
- 기존 승인 검사(approval ref 매칭)가 가린 뒤에도 깨지지 않는지 확인 — 가린 ref는 이후 같은 ref 승인 검사에 쓰이지 않는 과거 기록뿐이어야 한다(테스트로 확인).
- 가드(`am/guard.py`)가 이 명령을 일반 am 명령처럼 허용하는지 확인(필요하면 허용 목록에 추가, 상태 파일 직접 편집 금지 규칙은 그대로).
- 테스트(`tests/test_cli.py` 등): 제목·이벤트·승인 ref 모두 가려짐, dry-run은 쓰지 않음, 4자 미만 거절, 0곳 처리, 출력·이벤트에 원문 없음.
- README 또는 AGENTS.md의 상태 변경 명령 목록에 한 줄.

## 확인
`python -m unittest discover -s tests` 통과, CI(Ubuntu·Windows) 통과.

## 보고 (worker_done)
명령 사용법, 테스트 결과, PR 번호.
