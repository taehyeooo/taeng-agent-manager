# 쉽앤핑 T41-rebase — PR #38 main 충돌 해결만

너는 Orca 작업 에이전트(Codex)다. 브랜치 `fix/T41-usage-chart`(PR #38)는 검수를 통과했지만 T39(PR #36)가 main에 들어와 충돌한다. **origin/main을 PR 브랜치에 병합해 충돌만 해결**한다. 기능 코드는 바꾸지 않는다. 머지 금지.
명령은 경로를 그대로 하나씩(셸 변수·명령 치환·인터프리터 한 줄 실행 금지), 파일은 Read·Write(편집) 도구로.

- 위임 로그·비교 페이지(`docs/design/qa/index.html`) 등 목록 파일은 **양쪽 항목을 모두 보존**.
- 코드 파일(Layout·스타일 등)이 충돌하면 T39 변경과 T41 변경을 둘 다 살리고, `web` 테스트·빌드·린트를 로컬에서 통과시킨다. T39의 app.css 변경과 T41의 chart.css·layout.css가 같이 적용되는지 1440px·390px로 한 번 캡처해 확인.
- push 후 `gh pr checks 38` 통과, PR 본문에 "main 병합 충돌 해결" 한 줄. **끝나면 반드시 worker_done**(충돌 파일 목록·해결 방식).
