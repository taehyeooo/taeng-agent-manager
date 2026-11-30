# T80 PR #76 충돌 풀기 (브랜치 docs/T80-demo-video, 머지 금지)

너는 작업 에이전트(Claude Code)다. PR #76(docs/T80-demo-video, 9dbe2a8)이 main과 충돌(CONFLICTING)이라 병합할 수 없다. main을 이 브랜치에 merge해서 충돌을 푼다(rebase·강제 push 금지).
셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read·Write·Edit 도구를 사용하세요(sed -i·heredoc 금지, 커밋 메시지는 Write로 파일에 쓰고 `git commit -F`). check-deliverables.sh는 가드에 막히니 돌리지 말 것. 가드에 막히면 `orca orchestration ask`.

## 할 일
1. `git fetch origin` → `git merge origin/main`.
2. 충돌 해결 원칙: main 쪽 기능 코드(web/src, worker, supabase)는 main 그대로. 이 브랜치의 산출물(docs/presentation/demo/*, web/qa/t80-demo-video.mjs, prompts/tasks/T80*.md)은 이 브랜치 그대로. 기록 파일(docs/위임로그/*.md, knowledge-base 등)은 양쪽 내용을 모두 남긴다.
3. `web`에서 `npm ci` 후 `npm test`와 타입 검사가 main과 같은 결과인지 확인(이 브랜치가 기능 코드를 바꾸지 않았는지 `git diff --stat origin/main...HEAD`로 확인 — 산출물·qa 스크립트·기록 파일만 남아야 한다).
4. 일반 push → worker_done.

## 보고
충돌 파일과 해결 방식, `git diff --stat origin/main...HEAD` 결과, 테스트 결과, 커밋.
