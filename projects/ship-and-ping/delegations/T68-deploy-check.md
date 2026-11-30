# T68 배포 준비 점검 — 외부 확인 워커 배포 절차 (읽기만, 코드 수정 금지)

너는 점검 에이전트(Claude Code)다. 코드를 고치지 말고 읽기만 한다. 셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 파일은 Read 도구로. 비밀값을 출력하지 마라(`gh secret list`처럼 이름만 보는 명령은 괜찮다).
대상: `origin/feat/T68-external-probe`(PR #64)의 `.github/workflows/deploy.yml`, `worker.yml`, `worker/wrangler.probe.toml`, `worker/src/external-probe.mjs`, `supabase/migrations/20261130000100_external_probes.sql`, 그리고 main의 기존 `worker/wrangler.toml`.

## 답할 것
1. 운영 배포 순서(DB 마이그레이션 → 기존 worker → 새 probe 워커 → pages)와 각 단계의 정확한 명령. `gh workflow run deploy.yml -f target=...`에 probe 대상이 있는지, 없으면 어떻게 배포되는지.
2. probe 워커에 새로 필요한 비밀값·환경 변수 이름과, 이미 레포/Cloudflare에 있는지(`gh secret list -R ship-and-ping/ship-and-ping-backend`, `gh variable list`로 이름만). 없으면 누가 무엇을 넣어야 하는지.
3. Cloudflare Workers 무료 요금제 한도: cron 트리거 개수(계정 전체), 호출당 서브요청 50, CPU 시간. probe 워커가 그 안에 드는지(앱 수가 늘 때 포함).
4. 롤백 방법: probe 워커 끄기, 마이그레이션 영향(되돌릴 SQL이 필요한지), 기존 worker 이전 버전 복귀.
5. 배포 직후 확인할 것(대시보드 화면, DB 행, 로그).

## 보고
`orca orchestration worker_done`: 위 5개를 표로, 막힐 수 있는 점(사용자 작업 필요 여부) 맨 위에.
