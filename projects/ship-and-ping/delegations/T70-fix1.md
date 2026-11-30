# T70 병합 전 수정 (같은 브랜치 feat/T70-process-identity, PR #68, 머지 금지)

너는 작업 에이전트(Claude Code)다. PR #68(d07daef)을 이어서 고친다. 셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read·Write 도구를 사용하세요. 반례 먼저(CI 실패 확인) → 수정 → 일반 push → `gh pr checks 68` → worker_done. 로컬 Docker 금지. **PR 병합 금지.** web/src의 issue-prompt.ts·incident-diagnosis.ts·Monitor.tsx·monitor-data.ts·styles는 건드리지 마라(T74·T76 진행 중).
## 중간1 (가장 중요) 000200_process_identity.sql:14·16·80
서비스 역할 DB RPC로 들어온 `1796000000.0` 같은 실수형이 clean_resources를 통과해 보존되고, 판정에서 bigint 텍스트 변환 시 22P02 → evaluate_app 예외 처리로 **그 앱 판정 전체가 빈 결과**가 될 수 있다. clean_resources에서 정수 값만 받게(n=trunc(n) 그리고 저장도 정수로 정규화) 하고, 판정 쪽 변환도 numeric→bigint로 안전하게. 반례 테스트: 1796000000.0 입력 → 저장 정수, 판정 정상.
## 중간2 web/src/server-prompt.ts:13, examples/with-server/connect.txt:25, browser-only/connect.txt
Python에서 모듈 preload 후 fork(gunicorn --preload 등)하면 교체 워커도 같은 값을 상속 → 재시작 전 CPU로 오경보. 안내를 "모듈 import 시점이 아니라 **워커 프로세스가 시작될 때(fork 뒤)** 값을 정하라"로 바꾸고, Node cluster·gunicorn 예시 한 줄씩. 스냅샷 갱신.
## 낮음
- scripts/t10-scenario.mjs:495·517 정규식이 접두어만 봐서 CPU·대기열 내용을 지워도 통과 → 핵심 단어(예: CPU, 대기) 포함까지 확인하게.
- SQL 88줄 같은 초 재시작 충돌·미래 시각 같은 값 신뢰 한계는 PR 본문 한계에 적기.
## 보고
worker_done: 바꾼 줄, 반례(수정 전 실패), CI.
