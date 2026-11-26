# 쉽앤핑 T24 4차 수정 — 헤더·쿠키 모든 형태 (같은 브랜치·같은 PR #23)

너는 Orca 작업 에이전트(Codex)다. 브랜치 `fix/T24-sanitize-followups`(PR #23)에 커밋을 더한다. **머지 금지.**
명령은 경로를 그대로 하나씩(셸 변수·명령 치환·인터프리터 한 줄 실행 금지), 파일은 Read·Write(편집) 도구로. 시작 전 `git fetch origin` → `git merge origin/main`.
원칙: **더 가리는 쪽.** 공통 시험표에 사례, Rust·web·DB 세 곳 같은 결과. 20261126200000은 운영 미적용 — 같은 파일 수정.

## 이번에는 검수가 한 형태씩 찾아내지 않도록 **형태 전체를 한 번에** 덮는다
1. 민감한 이름 집합 S = Authorization, Proxy-Authorization, Cookie, Set-Cookie, X-Api-Key, Api-Key, X-Auth-Token, X-Access-Token, X-CSRF-Token, 그리고 기존 키 이름 규칙(token/key/secret/password/passwd/pwd 포함 — camelCase·PascalCase·`_`·`-` 경계)에 걸리는 모든 이름. 대소문자 무관.
2. S의 이름이 **어떤 형태로 와도** 값 전체를 가린다 — 아래 형태 표를 모두 시험표에 넣는다:
   - `Name: value` / `Name : value` / 줄 시작·중간
   - `Name=value` (쿼리·폼·쿠키 안, `&`·`;`·공백·끝까지)
   - JSON: `"Name":"value"`, `"Name" : "value"`, `'Name':'value'`, 이스케이프·이중 이스케이프, 배열 값, 객체 값, 숫자 값
   - `Name => value`, `Name -> value`, `Name, value`(로그 튜플)
   - URL 인코딩: `Name%3Dvalue`, `Name%3Avalue`
   - 쿠키 값 안의 여러 쌍: `Cookie: a=1; sid=abc; token=x` → 쿠키 헤더 값 **전체** 가림, `Set-Cookie: sid=abc; Path=/; HttpOnly` → 값 전체 가림
   - 값 스킴: Bearer·Basic·Token·ApiKey·Digest·스킴 없음
3. 소문자 합성어: `privatekey`, `accesskey`, `secretkey`, `apikey`, `clientkey`, `authkey`, `sessionkey`, `signingkey`, `encryptionkey`, `masterkey`는 명시 목록으로 가림(keyboard·monkey·hockey·turkey·whiskey·donkey 오탐 없음을 시험표로).
4. 시험표 끝에 **"형태 × 이름" 조합 표**를 생성하는 방식(예: 이름 목록 × 형태 템플릿을 테스트 코드에서 조합해 세 구현에 모두 돌리기)으로 빠짐을 줄인다 — 고정 시험표 + 조합 테스트.
5. 결과 문서·PR 본문에 '남은 위험'(사람 이름·주소 같은 자유 텍스트 개인정보는 규칙으로 못 잡음 등)을 명시.

## PR
같은 PR #23에 커밋 추가, 테스트·`gh pr checks` 통과, main 충돌 없음. 머지 금지. **끝나면 반드시 worker_done**.
