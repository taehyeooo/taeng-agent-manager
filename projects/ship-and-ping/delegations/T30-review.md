# 쉽앤핑 T30 검증 — 오류 종류 저장 규칙 마무리 PR 교차 검수 (구현은 Codex)

너는 검증 에이전트다. **고치지 않는다. 지적만 한다.** 커밋·push·머지·PR 댓글 금지. 테스트를 직접 돌리지 말고 CI(7개 통과) 근거로(맥 CPU 절약).
대상: PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/28 (브랜치 `fix/T30-error-followups`). 지시문 `prompts/tasks/T30.md`.
명령 규칙: 셸 변수·명령 치환·heredoc·인터프리터 한 줄 실행·`>` 리다이렉트 금지. 읽기는 Read, 검색은 Grep.

배경: 사용자 결정 "오류 문구는 짧게만 저장"(T24, 운영 적용됨). T30은 T24 검수 낮은 지적 정리: (1) 연결 요청문 문구, (2) error_kind·error_name·step에 긴 무작위 토큰(ghp_…·AKIA…) 저장 안 함, (3) 표시 문구 일치·종류 집계, (4) 벤치 경계.

## 할 일
1. `/reviewflow:review` 4관점.
2. 무작위 토큰 판정(opaque 검사)이 세 구현(Rust·web·DB)에서 같고, 정상 오류 종류(TypeError, ECONNRESET, http_500, network, timeout, 긴 Java 클래스 이름 등)를 잘못 버리지 않는지. 기대값이 노출 방향으로 바뀐 곳이 없는지.
3. 새 마이그레이션 `20261126300000_opaque_diagnostics.sql` 운영 적용 안전성(운영은 20261126200100까지 적용됨, 데이터 거의 없음).
4. 연결 요청문·명세·예제·T10 시나리오 정합.
## 보고 (마지막 메시지, 한국어)
판정 tests/review/security pass·fail · 심각도 순 지적(파일:줄) · 마이그레이션 의견.
