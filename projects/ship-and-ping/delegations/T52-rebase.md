# 쉽앤핑 T52-rebase — PR #48 main 충돌 해결만

너는 Orca 작업 에이전트(Codex)다. 브랜치 `fix/T52-issue-prompt-context`(PR #48)는 검수를 통과했지만 main(T49·T51 병합)과 충돌한다. **origin/main을 PR 브랜치에 병합해 충돌만 해결**한다. 기능 변경 금지, main 합치기 금지.
명령은 경로를 그대로 하나씩(셸 변수·명령 치환·인터프리터 한 줄 실행 금지), 파일은 Read·Write(편집) 도구로.
- 목록 파일(위임 로그 등)은 양쪽 보존. 코드 충돌(issue-prompt.ts, Monitor.tsx 등)은 T51(버전 허용 목록·문제별 복사)과 T52(부하·동시 장애 맥락)를 둘 다 살린다. 마이그레이션 파일명·순서 충돌 없는지 확인.
- 웹 테스트·빌드·린트 로컬 통과, push 후 `gh pr checks 48` 통과, PR 본문에 "main 병합 충돌 해결" 한 줄. **끝나면 반드시 worker_done**(충돌 파일 목록).
