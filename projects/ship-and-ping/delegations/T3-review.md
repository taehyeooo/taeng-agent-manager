# 쉽앤핑 T3 검증 (교차 검증 — 구현은 Codex)

너는 검증 에이전트다. **코드를 고치지 않는다. 지적만 한다.** 커밋·push·머지·PR 댓글 금지.

대상: PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/3 (브랜치 `feat/T3-db-schema`)
기준: `db.md`, 기능명세서 2·4·5·9·10장(C1·C3·C4·C10), 지시문 `prompts/tasks/T3.md`

## 명령 규칙 (꼭 지킬 것 — 어기면 사람 확인 창에 멈춘다)
- 셸 변수(`f=…`), 명령 치환(`$(…)`), heredoc, `awk`·`python` 등 인터프리터 실행, 파일 리다이렉트(`>`)를 쓰지 마라. 경로를 그대로 써서 명령을 하나씩 실행하고, 파일 읽기는 Read 도구, 검색은 Grep 도구를 쓴다.
- reviewflow 스크립트가 경로를 출력하면 그 경로를 문자 그대로 다음 명령에 쓴다.
- 그래도 꼭 필요한 명령이 확인을 요구하면 실행하지 말고 `orca orchestration ask`로 매니저에게 물어라.

## 할 일
1. `/reviewflow:review`로 이 PR 리뷰(정확성·테스트·보안/시크릿·프로젝트 규칙 4관점, 지적 재확인).
2. 추가 확인:
   - RLS: 회원 A가 B의 행을 읽을 수 있는 테이블·뷰·함수가 하나라도 있는지(특히 `security definer` 함수의 소유자 확인, `search_path` 고정, 회원 EXECUTE 권한 회수)
   - `app_keys.key_hash` 노출 경로, `issue_key` 원문 한 번만 반환·재발급 24시간
   - `ingest_batch`: 중복 batch 무시, 동시성(같은 칸 upsert 경합), 잘못된 payload, 오류 예시 20개 유지
   - 개인정보 열이 없는지(기능명세서 4.2), 요청 원본 저장 안 하는지
   - `db.md`와 다른 점과 그 이유가 타당한지(PR 본문)
   - 커밋 형식: 레포 규칙은 `타입: 내용`(feat·fix·docs·test·chore·refactor). `ci:` 커밋이 하나 있다 — 스쿼시 병합 시 PR 제목만 남는지 확인해 심각도 판단
3. 로컬 테스트 재실행은 Docker가 필요하면 생략하고 CI 결과(database job)를 근거로 쓴다.

## 보고 (마지막 메시지, 한국어)
- 판정: tests pass/fail, review pass/fail, security pass/fail
- 심각도 순 지적(파일:줄, 무엇·왜)
- 확인한 명령과 결과
