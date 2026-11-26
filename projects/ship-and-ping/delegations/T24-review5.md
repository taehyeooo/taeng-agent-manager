# 쉽앤핑 T24 5차 검증 — 헤더·쿠키 형태 전체 덮기 확인 (PR #23, 커밋 90ec6dd)

너는 검증 에이전트다. **고치지 않는다. 지적만 한다.** 커밋·push·머지·PR 댓글 금지.
명령 규칙: 셸 변수·명령 치환·heredoc·인터프리터 한 줄 실행·`>` 리다이렉트 금지. 읽기는 Read, 검색은 Grep. CI(7개 통과) 근거.
지시문 `prompts/tasks/T24.md`(4차 수정 절 포함), 결과 문서 `docs/verification/2026-11-26-T24.md`. 4차 검수 커밋 97a07cf → 90ec6dd 차이를 본다.

4차 수정 요구: 민감한 이름 집합(Authorization, Proxy-Authorization, Cookie, Set-Cookie, X-Api-Key, Api-Key, X-Auth-Token, X-Access-Token, X-CSRF-Token + token/key/secret/password/passwd/pwd 포함 이름, camelCase·PascalCase)이 모든 형태(`Name: v`, `Name=v`, JSON·따옴표·이스케이프·이중 이스케이프·배열·객체·숫자 값, `=>`·`->`·튜플, URL 인코딩, 쿠키 여러 쌍·Set-Cookie 값 전체, 스킴 Bearer·Basic·Token·ApiKey·Digest·없음)에서 값 전체 가림. 소문자 합성어 명시 목록(privatekey 등)·일반 단어 오탐 없음. 이름×형태 조합 테스트(1120건)를 세 구현에서.

## 할 일
1. 요구 반영 표(파일:줄). 조합 테스트가 세 구현을 **실제로** 돌리는지(웹만 돌고 Rust·DB는 일부만 등) 확인.
2. **보안 판정 기준을 분명히**: 명세 4.2 금지 항목(입력값 이름·전화·이메일, 본문, 쿠키·토큰, 쿼리 문자열, 주소 안 실제 값, 계정 ID)이 규칙으로 잡을 수 있는 형태에서 남는 경우만 fail. 자유 텍스트 이름·주소처럼 규칙으로 원리상 못 잡는 것은 '남은 위험' 기록이 있으면 pass.
3. 지금까지 4번의 검수에서 찾은 사례가 모두 시험표에 남아 있는지(회귀 방지).
4. 성능: 정제 함수가 Worker CPU 10ms 예산(64KB·100건)에 들어가는지 — 정규식 수·역추적 위험(ReDoS) 점검.
5. 마이그레이션 두 건 운영 적용 의견.
## 보고 (마지막 메시지, 한국어)
판정 tests/review/security pass·fail · 요구 반영 표 · 새 문제(심각도 순) · 성능 의견 · 마이그레이션 의견.
