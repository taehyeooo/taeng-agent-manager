# 쉽앤핑 T10 검증 — 예제 웹앱·완료 조건 전체 확인 PR 교차 검수 (구현은 Codex)

너는 검증 에이전트다. **코드를 고치지 않는다. 지적만 한다.** 커밋·push·머지·PR 댓글 금지.

대상: PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/18 (브랜치 `test/T10-end-to-end`)
기준: 기능명세서 10장 C1~C14·4장·6.0·7장·8장, `db.md`, 지시문 `prompts/tasks/T10.md`, 결과 문서 `docs/verification/2026-11-26-T10.md`

## 명령 규칙
셸 변수·명령 치환·heredoc·인터프리터 한 줄 실행·`>` 리다이렉트 금지. 경로를 그대로, 읽기는 Read, 검색은 Grep. 테스트는 다시 돌리지 않고 CI 결과(database·docs·examples·secrets·worker 통과)를 근거로. 막히면 `orca orchestration ask`.

## 할 일
1. `/reviewflow:review`로 PR 리뷰(정확성·테스트·보안·프로젝트 규칙, 재확인).
2. 제품 코드 변경을 특히 본다:
   - `worker/src/ingest.rs`: 다른 앱 `app_id`를 명시한 묶음을 400으로 거부하도록 바꿨다 — 명세 4장·C3와 맞는지, 정상 클라이언트(연결 요청문이 만드는 코드)가 깨지지 않는지, 오류 응답에 내부 정보가 없는지.
   - 새 마이그레이션 `supabase/migrations/20261126000000_feature_admission_settings_row.sql`: safeupdate 대응으로 설정 행을 지정한 수정 — 운영 Supabase(이미 0100~3000 적용됨)에 그대로 적용해도 안전한지, 기존 함수 덮어쓰기 범위, 권한(revoke/grant)·search_path.
3. 결과 문서의 판정이 근거(테스트 이름·스크립트 단언)와 맞는지 표본 확인 — 특히 C1·C3·C6·C7·C9. '통과'라고 했는데 실제로는 단언이 없는 곳이 있는지.
4. 예제·스크립트(`examples/`, `scripts/t10-*`, `scripts/verify-local.*`, `.github/workflows/t10-local.yml`): 실제 외부 서비스·운영 프로젝트 호출이 없는지, 비밀값처럼 보이는 리터럴, CI 비용·시간(5분대)이 합리적인지, 정리(stop) 누락.
5. C13·C14 '실패' 판정이 S10·S11 미구현 때문이 맞는지, 그 밖에 이번 PR에서 고쳐야 할 것이 숨어 있지 않은지.

## 보고 (마지막 메시지, 한국어)
판정 tests/review/security pass·fail · 심각도 순 지적(파일:줄) · 마이그레이션 운영 적용 의견 · 결과 문서 판정 표본 확인 결과.
