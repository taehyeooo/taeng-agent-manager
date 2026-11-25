# 쉽앤핑 T5 4차 수정 — 키 가림 규칙 확정 (PR #8, 브랜치 feat/T5-web-onboarding)

너는 Orca 작업 에이전트(Codex)다. **기존 작업 폴더(feat/T5-web-onboarding)**에서 이어서 고치고 같은 PR #8에 push한다. 머지 금지.
먼저 `git status`·`git log -1`로 브랜치 확인, `git fetch origin` 후 origin/main이 앞서 있으면 merge.

4차 재검증: 3차 지적 4건 해결, 권한 정상. 보안 회귀 1건(중간): '접두사 바로 뒤 영숫자 16자' 규칙이 `sk_live_…`·`sk_test_…`·`pk_live_…`·`rk_live_…` 형식을 놓침(수집 시 error_message·error_kind·step·제안 이름과 웹 화면에 원문이 남음).

## 매니저 확정 규칙 (웹·DB·명세 모두 같게)
- 짧은 접두사 `sk_`·`pk_`·`rk_`: **앞 글자가 ASCII 영숫자가 아니고**(문자열 시작 포함. 정규식 `\b`·PG `\m` 대신 명시적 `[^A-Za-z0-9]` 판정으로 웹·DB 결과를 일치시킴) **접두사 뒤에 `[A-Za-z0-9_]`가 16자 이상** 이어질 때 가림. `desk_`·`/task_list`는 계속 제외, `sk_live_51H…`는 가림.
- 고유 접두사 `sp_srv_`·`sp_pub_`·`sb_secret_`·`sb_publishable_`: 그대로(앞뒤 글자가 붙어도 가림, 대소문자 무관).
- 한글 바로 뒤에 붙은 `sk_…`도 '앞 글자가 ASCII 영숫자가 아님'이므로 가림 — 웹·DB 같은 결과를 테스트로.
- 기능명세서 6.0 문장을 v1.3.2로 고치고, 테스트에 `sk_live_`·`sk_test_`·`pk_live_`·`rk_live_`·한글 뒤 사례 추가(웹 테스트·pgTAP 모두). DB는 새 마이그레이션(기존 파일 수정 금지).
- 낮음: mask 변경으로 route 구분 결과가 바뀌는 점은 출시 전이라 PR 본문에 메모만.

명령 규칙: 셸 변수·명령 치환·인터프리터 한 줄 실행 대신 경로를 그대로, 파일은 편집 도구로. 커밋 타입은 feat·fix·docs·test·chore·refactor.
끝나면 `gh pr checks 8`까지 확인하고 worker_done(바뀐 파일·테스트 수·CI).
