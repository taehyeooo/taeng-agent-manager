# T72 1차 수정 — 성공 증거만 세기 (같은 브랜치 fix/T72-saturation-recovery, PR #69, 머지 금지)

너는 작업 에이전트(Claude Code)다. PR #69(8f3e3ed)를 이어서 고친다. 셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read·Write 도구를 사용하세요. 반례 테스트 먼저(CI에서 실패 확인) → 수정 → 일반 push → `gh pr checks 69` → worker_done. 로컬 Docker 금지. **PR 병합 금지.**

## 높음 (Codex 검수)
000300:39-40이 5xx도 포함하는 request_flow_seconds.completed와 중단 요청도 포함하는 queue_minutes.samples를 "성공 완료"로 센다. 반례: ① 테스트 62줄 직후 `UPDATE private.request_flow_seconds SET completed=1,interrupted=0;`(성공 0건·HTTP 500 한 건) → v1 해결됨 ② `INSERT INTO private.queue_minutes SELECT * FROM saved LIMIT 1;`(완료 0건·큐 표본만) → v1 해결됨. 둘 다 미해결이어야 한다.
- 성공 증거를 **그 두 분·그 기능·그 버전**에 귀속되는 성공 응답(2xx/3xx 등 레포에서 성공으로 정의된 것)으로만 센다. 분 단위 성공 자료가 어디 있는지(stats_5m·attempts·request_flow_seconds의 다른 컬럼 등) 레포에서 찾아 근거로 쓰고, 분 단위로 성공을 구분할 자료가 없으면 5분 버킷 성공 수 등 대안과 그 한계를 PR에 적어라.
- 위 두 반례를 테스트에 추가해 미해결 단언.
## 참고(낮음, 보고만)
서버 표본은 분마다 첫 수신 표본만 저장해 두 분의 짧은 CPU 하락을 구분 못 함 — PR 본문 한계에 적기.
## 동시에 도는 작업 — 건드리지 말 것
web/ 전부(T74), web/src/server-prompt.ts·examples·마이그레이션 000200(T70).
## 보고
worker_done: 성공 자료 출처, 바꾼 줄, 반례 테스트(수정 전 실패), CI.
