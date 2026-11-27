# 쉽앤핑 T41-fix2 — PR #38 재검수 지적 3건

너는 Orca 작업 에이전트(Codex)다. 기존 브랜치 `fix/T41-usage-chart`(PR #38)에 이어서 커밋한다. **머지 금지.** Windows — 웹 테스트·빌드·캡처는 로컬.
명령은 경로를 그대로 하나씩(셸 변수·명령 치환·인터프리터 한 줄 실행 금지), 파일은 Read·Write(편집) 도구로. 먼저 `prompts/tasks/T41.md`를 읽는다. app.css 수정 금지.

## 고칠 것
1. [P2] `web/src/Chart.tsx:157–163` — ↑↓ 키 기본 동작까지 막아 그래프에 초점이 있으면 페이지가 안 내려간다. **←→(그리고 Home/End)만** 처리하고 ↑↓는 브라우저 기본(스크롤)으로 둔다.
2. [P2] `web/src/styles/chart.css:54` — `touch-action: pan-y`만 허용해 그래프 위에서 두 손가락 확대가 막힌다 → `pan-y pinch-zoom`.
3. [P3] `Chart.tsx:154` — 마우스로 띄운 툴팁이 Escape로 안 닫힘(슬라이더 초점일 때만 처리) → 문서 수준 Escape로 마우스 툴팁도 닫기(초점 툴팁 규칙과 충돌 없게).
각각 회귀 테스트 + 변형 검사.

## 마무리
테스트·빌드·린트·비밀값 검사 후 push, `gh pr checks 38` 통과, PR 본문 갱신. 머지 금지. **끝나면 반드시 worker_done**.
