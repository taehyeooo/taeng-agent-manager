# 쉽앤핑 T73 검수 — PR #67 docs/deploy.md 외부 확인 절 (Codex 교차 검수, 수정 금지)

너는 검수 에이전트(Codex)다. 지적만 한다. PR: https://github.com/ship-and-ping/ship-and-ping-backend/pull/67. 셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 파일은 Read 도구로. PR 댓글 금지.
1. 7장 내용이 실제 코드와 맞는지: worker/wrangler.probe.toml, worker/src/external-probe.mjs, .github/workflows/deploy.yml(target=probe), supabase/migrations/20261130000100_external_probes.sql과 대조(Worker 이름, cron, 비밀값 이름, 묶음 크기 12, 서브요청 수, disabled 컬럼, 조회 SQL 컬럼명).
2. 비밀값 실제 값·토큰이 문서에 없는지, 명령이 안전한지(대화형 터미널 안내 포함).
3. 1장의 'Cron 두 개 1,441회' 문장이 probe 추가 후 틀린 정보가 되는지.
보고: `orca orchestration worker_done` — 결론(높음 없으면 통과), 지적(심각도·줄), `gh pr checks 67` 결과.
