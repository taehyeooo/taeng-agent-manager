# 쉽앤핑 T30 재검증 — 지적 수정 확인 (PR #28, 커밋 7f224b7)

너는 검증 에이전트다. **고치지 않는다. 지적만 한다.** 커밋·push·머지·PR 댓글 금지. 테스트를 직접 돌리지 말고 CI 근거(맥 CPU 절약).
명령 규칙: 셸 변수·명령 치환·heredoc·인터프리터 한 줄 실행·`>` 리다이렉트 금지. 읽기는 Read, 검색은 Grep.
1차 검수 커밋 4b460eb → 7f224b7 차이를 본다. 지시문 `prompts/tasks/T30.md`.

1차 지적: [높음] opaque를 값 전체에 적용해 NullPointerException·QuotaExceededError·upstream_http_502·ERR_HTTP2_PROTOCOL_ERROR·submitPaymentForm 이 세 구현 모두 NULL, 시험표 60자 사례를 a.a.a. 형태로 바꿔 은폐. [높음] 마이그레이션 백필이 정상 값을 NULL. [중간] 점·공백 우회, ghp_/AKIA 접두 없음. [중간] monitor.test.tsx 목이 select 무시. [낮음] 백필 pgTAP, 위임 로그 표 깨짐.
수정 지시: 조각(. _ - 공백) 단위 판정 — 16자 이상이고 숫자 섞임/불규칙 대소문자/알려진 토큰 접두(ghp_ gho_ ghs_ github_pat_ AKIA ASIA xox[abpr]- AIza sk- glpat-)면 저장 안 함, 영문자만의 CamelCase·대문자 단어 조각은 예외. 기대값 은폐 금지. 백필은 새 기준에서 저장 안 함일 때만 NULL.

## 할 일
1. 지적별 수정 표(파일:줄). 정상 이름 5개가 세 구현에서 저장되는지, 60자 정상 사례가 원래대로인지.
2. 토큰 차단: 접두 토큰·숫자 섞인 무작위·우회 조합(x.+토큰, pkg.+토큰+Error, 한글+토큰)이 막히는지. 반대로 정상 이름이 막히는 새 오탐(예: `ECONNREFUSED`, `ERR_SSL_PROTOCOL_ERROR`, `org.springframework.dao.DataIntegrityViolationException`, `ResizeObserverLoopError`, `http_status_502`)이 없는지.
3. 백필 pgTAP의 효력, 마이그레이션 운영 적용 안전성.
4. 기대값이 노출 방향으로 바뀐 곳이 없는지.
## 보고 (마지막 메시지, 한국어)
판정 tests/review/security pass·fail · 표 · 새 문제(심각도 순, 파일:줄) · 마이그레이션 의견.
