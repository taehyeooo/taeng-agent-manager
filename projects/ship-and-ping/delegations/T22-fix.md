# 쉽앤핑 T22 수정 — 교차 검수 지적 반영 (같은 브랜치·같은 PR #20)

너는 Orca 작업 에이전트(Codex)다. 브랜치 `feat/T22-password-login`(PR #20)에 커밋을 더한다. **머지 금지.**
명령은 경로를 그대로 하나씩(셸 변수·명령 치환·인터프리터 한 줄 실행 금지), 파일은 Read·Write(편집) 도구로. 먼저 `prompts/tasks/T22.md`를 읽는다.
**루트 `README.md`는 고치지 않는다**(T11 작업자가 고른 메뉴 표 D4를 갱신한다).

## 고칠 것 (Claude reviewflow 검수, 테스트 먼저)
### 중간 — 테스트 공백
1. `web/src/data.ts:91` 비밀번호 복구(PASSWORD_RECOVERY) 이벤트가 다시 전달되는 경우
2. `web/src/data.ts:263` 비밀번호 있음 표식·`hasPassword` 판정(링크로만 가입한 회원 / 비밀번호 있는 회원)
3. `web/src/data.ts:254` 오류를 삼키는 범위 — 삼켜도 되는 오류만 삼키고 나머지는 화면에 오류 상태로
4. `web/src/AuthPage.tsx:34` 8자 미만·너무 쉬운 비밀번호 제출 차단
5. `web/src/App.tsx:336` 재설정 완료·취소·만료 때 recoveryUser 정리
### 낮음
6. `web/README.md:17` 재설정 리디렉트(`/reset-password`) 설정 안내 추가
7. `AuthPage.tsx:67-69` 오류 원인 구분(네트워크·요청 너무 많음(429)·그 밖) — 단 계정 존재 여부는 여전히 드러내지 않는다. 비밀번호 찾기 재요청 429도 같은 원칙.
8. `Account.tsx:163` 재조회 실패 때 "로그아웃 실패"로 잘못 보이는 문구
9. 디자인 규칙: 오류는 해당 칸 아래, 진행 중 `aria-busy`, 가운뎃점 나열 문장 정리
10. 위임 로그 T22 행에 수정 반영(`docs/위임로그/김태형.md`의 T22 행만)

## PR
같은 PR #20에 커밋 추가, 테스트·빌드·`gh pr checks` 통과. 머지 금지. **끝나면 반드시 worker_done**.
