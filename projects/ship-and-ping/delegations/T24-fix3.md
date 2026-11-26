# 쉽앤핑 T24 3차 수정 — 보안 미통과 반영 (같은 브랜치·같은 PR #23)

너는 Orca 작업 에이전트(Codex)다. 브랜치 `fix/T24-sanitize-followups`(PR #23)에 커밋을 더한다. **머지 금지.**
명령은 경로를 그대로 하나씩(셸 변수·명령 치환·인터프리터 한 줄 실행 금지), 파일은 Read·Write(편집) 도구로.
1. 먼저 `git fetch origin` → `git merge origin/main`(T27 병합분, rebase·강제 push 금지). 위임 로그 겹침은 양쪽 행 모두 보존.
원칙: **덜 가리는 쪽보다 더 가리는 쪽.** 모든 사례를 공통 시험표에 넣고 Rust·web·DB 세 곳 같은 결과. 마이그레이션 20261126200000은 아직 운영 미적용 — 같은 파일 수정 가능.

## 고칠 것 (테스트 먼저)
1. **필수(회귀)**: camelCase·PascalCase 키 이름 — `privateKey`, `accessKey`, `clientKey`, `apiKey`, `ApiKey`, `secretToken`, `refreshToken`, `dbPassword`, `userPwd` 값 가림. keyboard·monkey·hockey·turkey 같은 일반 단어 오탐은 **소문자로 이어진 단어 안의 key**만 제외(즉 앞이 소문자이고 key도 소문자로 붙은 경우만 예외, 대문자 K로 시작하는 Key·_key·-key·key 단독은 가림). 오탐·누락 사례 모두 시험표에.
2. 공백·줄바꿈이 있는 JSON 객체 값: `"credentials": { "key": "x" }`, `"token" : "abc"`, 여러 줄.
3. Authorization 헤더: 스킴 없는 값(`Authorization: abc123`), `ApiKey xxx`, `Token xxx`, `Basic xxx`, `Bearer xxx` — 헤더 이름 뒤 값 전체 가림(대소문자 무관).
4. 13자리 주민·외국인등록번호 모양: YYMMDD 유효 + 7번째 자리 **1~8**이면 가림(외국인 5~8 포함).
5. **10자리 시각 예외 삭제**: 구분자 없는 순수 10자리 숫자는 모두 가린다(미국 번호 202~208 지역번호 등이 시각 범위와 겹침). 13자리 밀리초 예외(1577836800000~2082758399999, 주민 모양·Luhn 통과 제외)만 남긴다. 기능 깨짐 확인: 앱 버전(mask_version은 키 형식만), 경로 `:id` 판정은 영향 없게 테스트.
6. PR 본문·결과 문서에 남은 예외(13자리 밀리초)와 이유 갱신.

## PR
같은 PR #23에 커밋 추가, 테스트·`gh pr checks` 통과, main과 충돌 없음. 머지 금지. **끝나면 반드시 worker_done**.
