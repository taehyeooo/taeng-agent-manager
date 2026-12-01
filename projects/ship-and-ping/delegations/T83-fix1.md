# T83 수정 1 — PR #78 검수 지적 반영 (브랜치 fix/T83-no-baseline-slow, 머지 금지)

너는 작업 에이전트(Claude Code)다. PR #78 검수에서 나온 지적을 고친다. 같은 브랜치에 커밋, 일반 push → worker_done. **병합·운영 DB 적용 금지.**
셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read·Write·Edit 도구를 사용하세요(sed -i·heredoc 금지, 커밋 메시지는 Write로 파일에 쓰고 `git commit -F`). check-deliverables.sh는 가드에 막히니 돌리지 말 것. 로컬 DB 명령이 막히면 CI(gh pr checks 78)로 확인. 가드에 막히면 `orca orchestration ask`.

## 먼저 읽기
- 검수 보고 전문: `/private/tmp/claude-501/-Users-gimtaehyeong-orca-workspaces-ship-and-ping-backend-ship-and-ping-T83-review-opus/74c6b987-403e-4ba4-9d86-da7a5e528167/scratchpad/T83-review.md`
- PR #78의 마이그레이션 `supabase/migrations/20261130010800_no_baseline_slow.sql`, 테스트, ADR.

## 고칠 것 (테스트 먼저)
1. [중간] 재열림 차단(마이그레이션 79-80행 부근)에 범위 제한: 같은 `opened_version`이거나 최근 7일 안에 닫힌 절대 기준 문제만 막는다. 새 버전에서 2~5초로 다시 느려지면 다시 열린다. dismiss는 원래 뜻(24시간 미루기)을 유지하고, 속도가 회복돼 닫힌(quiet/해결) 문제는 막지 않는다 — 막는 건 "원래 느린 기능이라 사용자가 닫은 경우"뿐이 되도록. 근거를 ADR에 반영.
2. [낮음] 임시 기준선이 결함 구간 기록으로 오염되지 않게: 감지 대상 구간(및 열린 문제 구간)을 기준선 계산에서 빼거나, 감지가 늦어도 겹치지 않게 경계를 잡는다. ADR 문장과 일치시킨다.
3. [낮음] 기존에 열려 있던 absolute 문제가 p50≥2초면 quiet로 안 닫히는 운영 변화 — 의도된 동작인지 판단해 바로잡거나 ADR에 명시.
4. [낮음] 성능: queue_success_5m·incidents 조회에 app_id 조건을 넣어 인덱스를 타게. evaluate 부하 테스트(8초 제한)가 통과하는지 CI로 확인.
5. [낮음] 테스트 추가: 새 버전 재발 시 다시 열림, 기준선에서 문제 구간 제외, provisional 문제 해결로 닫힘, 19건/20건 경계.
6. web 타입(monitor-data.ts)은 T81(PR #79)에서 처리하므로 건드리지 않는다.

## 보고 (worker_done)
지적별 고친 내용 한 줄, 새 테스트 목록, CI 결과(gh pr checks 78), 커밋.
