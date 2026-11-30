# T79 병합 전 수정 (같은 브랜치 fix/T79-josa-toolbar, PR #75, 머지 금지)

너는 작업 에이전트(Claude Code)다. PR #75를 이어서 고친다. 셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read·Write·Edit 도구를 사용하세요(sed -i·heredoc 금지 — 가드에 막힘. 커밋 메시지는 Write로 파일에 쓰고 `git commit -F <파일>`). 웹 테스트·린트·빌드(web/) 실행 가능, 캡처 스크립트는 실행 금지(매니저가 함). Rust는 CI로. 일반 push → `gh pr checks 75` → worker_done. **PR 병합 금지.**
## 중간
1. 전역 CSS가 새 툴바를 덮음: main.tsx에서 App을 CSS보다 먼저 import해 app.css가 뒤에 오므로 app.css:825 `.workspace select`가 자동 갱신 메뉴에 테두리·배경·44px·radius를, app.css:527 `.monitor button[aria-pressed=false]`가 고르지 않은 기간 탭에 배경·색을 되살린다(dashboard.css:47 바쁨 상태 규칙도 짐). 특이도를 높여(예: `.monitor .monitor-toolbar …`) 확실히 이기게 하고, 테스트에서 실제 CSS 순서를 재현하는 렌더 테스트나 계산 스타일 단언을 추가할 수 있으면 추가.
2. dashboard.css:35·68 마우스 포인터에서 --tool-h 36px, 탭 사이 2px·묶음 안 4px — docs/design-system.md '누르는 곳 44px 이상, 사이 8px'에 맞추거나, 마우스 정밀 포인터(pointer:fine)에서만 작게 하는 예외를 디자인 시스템 문서에 명시.
3. josa.ts:39-42 영문 소문자 단어의 묵음 e 판정 오류(home·time·type·phone·online·iPhone·profile·mobile·google) — 확실하지 않은 영문 단어는 '이(가)' 병기로. 테스트 추가.
## 낮음
- 서버 쪽 조사: worker/src/notify/push.rs:119-127 푸시 제목 조사 판정이 한글만 봐서 영문·숫자·괄호 끝 이름은 항상 '이' → 웹 josa.ts와 같은 규칙으로(Rust로 옮겨 구현, 테스트 추가). worker/src/notify.rs:241 OTP 메일 '{code:06}을'은 끝자리 2·4·5·9면 '를' — 숫자 읽기 규칙 적용.
- incident-view.ts:1 머리 주석을 현재 사실대로. dashboard.css:54 hover 조건을 (hover:hover) and (pointer:fine)으로. dashboard.css:126-127 휴대폰에서 고른 탭 배경이 제목 왼쪽 선 밖으로 12px 나가지 않게.
보고: worker_done에 바꾼 줄, 테스트, CI.
