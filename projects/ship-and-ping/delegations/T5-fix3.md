# 쉽앤핑 T5 3차 재검증 수정 (PR #8, 브랜치 feat/T5-web-onboarding)

너는 Orca 작업 에이전트(Codex)다. **기존 작업 폴더(이미 feat/T5-web-onboarding 브랜치)**에서 이어서 고치고 같은 PR #8에 push한다. 머지 금지.
먼저 `git status`와 `git log -1`로 브랜치가 맞는지 확인하고, `git fetch origin` 후 origin/main이 앞서 있으면 merge.

교차 검증(3차) 결과: 보안 통과, review fail(중간 1 + 낮음 3). 테스트 먼저.

1. (중간) `web/.../Connect.tsx:303` 이름표 입력 `value={displayText(l.name)}` 때문에 입력할 때마다 NFKC·키 가림이 돌아 한글 조합 중 자모(ㅎ U+314E → U+1112)가 바뀌어 입력이 깨지고, 입력 중 `desk_` → `de[가림]`이 됨 → 입력 칸은 원문 그대로(불러올 때 한 번만 가린 값으로 초기화), 저장할 때 정규화·검증. IME 조합(compositionstart/end) 테스트 포함.
2. (규칙 조정, 매니저 결정) 키 가림 과탐: 짧은 접두사 `sk_`·`pk_`·`rk_`는 단어 경계가 있고 뒤에 16자 이상 영숫자가 이어질 때만 가림(`/task_list`, `desk_` 같은 일반 단어 제외). 서비스 고유 접두사 `sp_srv_`·`sp_pub_`·`sb_secret_`·`sb_publishable_`는 지금처럼 앞뒤 글자가 붙어도 가림. 기능명세서 6.0의 해당 문장도 이 PR에서 한 줄 고치기 허용(docs/specs 기능명세서만, version 1.3.1).
3. (낮음) 이름표 200 한도를 넘어 버려지는 확인은 '저장했어요'가 아니라 '200개를 넘어 저장하지 못했어요' 안내.
4. (낮음) 기존 부적합 url 앱은 이름 수정이 막힘(CHECK가 행 전체 갱신에 적용) → url 제약을 NOT VALID로 두거나 url이 바뀔 때만 검사하는 트리거로, 이름은 고칠 수 있게. pgTAP으로 확인(새 마이그레이션, 기존 파일 수정 금지).

명령 규칙: 셸 변수·명령 치환·인터프리터 한 줄 실행 대신 경로를 그대로 쓰고 파일은 편집 도구로. 커밋 타입은 feat·fix·docs·test·chore·refactor.
끝나면 `gh pr checks 8`까지 확인하고 worker_done(바뀐 파일·테스트 수·CI).
