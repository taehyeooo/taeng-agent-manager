# 쉽앤핑 T4 검증 지적 수정 (PR #11, Mac에서)

너는 Orca 작업 에이전트(Codex)다. Windows는 앱 제어 정책으로 Rust 테스트를 못 돌리므로 **Mac에서** 이어서 고친다. 머지 금지, 강제 push 금지.

## 시작
1. `git fetch origin` 후 `git switch feat/T4-ingest-worker` (없으면 `git switch -c feat/T4-ingest-worker --track origin/feat/T4-ingest-worker`). 지금 PR #11의 최신 커밋(c330a3a 이후)인지 확인.
2. **PR #10 브랜치를 합친다**: `git merge origin/fix/S1-sanitize-parity` — 공통 시험표(mask 46·route 10, 전화번호 ASCII 숫자 경계, 토큰 이름 접미사 규칙)와 웹·DB 정제가 들어온다. 충돌은 양쪽 의도를 살려 해결. 이 PR이 병합되면 PR #10 내용도 같이 main에 들어간다(매니저 결정).

## 고칠 것 (테스트 먼저)
1. **Rust 가림을 시험표 전체에 맞추기**: 토큰 이름 접미사 규칙(이름이 token·key·secret·password·passwd·pwd로 끝나면, 대소문자 무관, 이름은 `[A-Za-z0-9_-]*`, `=` 또는 `:` 뒤 값 가림, 이름은 남김 — 예 `refresh_token=[가림]`), 전화번호 ASCII 숫자 경계(영문 인접 `a01012345678`도 가림 — 시험표 기대값 기준). `shared_sanitize_vectors`가 56건 모두 통과해야 한다. 성능 회귀가 없는지 벤치 재측정(ASCII/한글).
2. **`lookup_key_app` 마이그레이션 추가**(새 파일): 키 해시 → app_id(폐기·만료 제외), security definer, search_path 빈 값, 실행 권한은 Worker가 쓰는 역할만. pgTAP 테스트(정상·폐기·만료·없음).
3. **미등록 키 조회 남용 막기**: 조회 실패(없는 키)를 키 해시 기준 60초 실패 캐시에 넣고, isolate 전체의 '조회 실패' 횟수를 1분 100회로 제한(넘으면 429). 앱 한도와 별개. 테스트.
4. **sendBeacon(매니저 결정)**: `Content-Type: text/plain` 본문에 한해 최상위 `key` 필드로 **수집 키(`sp_pub_`)만** 받는다. 서버 키(`sp_srv_`)는 헤더로만 — 본문으로 오면 400. 헤더와 본문 키가 둘 다 있으면 헤더 우선. 테스트.
5. **명세 갱신(이 PR에서 허용)**: 기능명세서 5.3(sendBeacon 본문 key 규칙), 5.1(조회 실패 한도 429), 9장(브라우저 키의 source=server는 그 기록만 dropped), version 1.3.3.
6. **테스트 공백 채우기**: lookup null→401, 조회 실패→503(rpc.js 목에 분기 추가), 429를 분 경계에 안정적으로(시각 주입), short_keys 재탐색·mask 겹침(panic 없는지), route OTHER 분기, feature-map 200 경계·항목 검증·400, CORS 헤더 검사.
7. 낮음: 한도를 저장 전에 차감하는 점은 PR 본문에 근거만(저장 실패 시 되돌리지 않음 — 남용 방지 쪽이 안전).

## 지킬 것
명령은 경로를 그대로 하나씩(셸 변수·명령 치환·인터프리터 한 줄 실행 금지), 파일은 편집 도구로. 키 모양 리터럴 금지(실행 중 조립). 커밋 타입은 feat·fix·docs·test·chore·refactor.

## 끝
push(작업 브랜치), `gh pr checks 11`로 worker·web·database·docs·secrets 전부 통과 확인. PR 본문 갱신(PR #10 합침, 변경 요약, 벤치). **반드시 worker_done**(바뀐 파일·테스트 수·벤치·CI).
