# T71 1차 수정 — 과부하 판정 범위 좁히기 (같은 브랜치 PR #66, 머지 금지)

너는 작업 에이전트(Codex)다. 브랜치 `fix/T71-saturation-prompt`(PR #66, 60f927d)를 이어서 고친다. 셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read·Write 도구를 사용하세요. 반례 테스트 먼저(실패 확인) → 수정 → 일반 push → `gh pr checks 66` → worker_done. **PR 병합 금지.** 장소 목록 과부하 요청문(스냅샷)은 검수에서 "좋다"고 평가됐으니 그 결과는 유지한다.

## 높음 — 과부하 우선 판정이 너무 넓음 (web/src/incident-diagnosis.ts:30-38, issue-prompt.ts:329)
kind를 보지 않고 auth·code·release 판정보다 먼저 돌며, CPU·steal을 serverContext.peaks(사건 구간 최대, 1분 표본 하나로도 충족)로 본다. 배포 직후 5xx 반복 failure 사건에 CPU 96% 표본 하나나 steal 30%만 있어도 "과부하 · 확신 높음"이 되고 "코드를 조사해 고쳐 줘"와 판단 순서가 빠진다.
- 과부하 우선은 kind=slow(그리고 slow_rule=saturation이면 확신 높음)에 한정. failure·silent·stall은 기존 판정 순서 유지(과부하는 보조 근거 한 줄 정도).
- CPU·steal은 peaks 대신 **감지 시점 값**(metric_at_open의 cpu_pct·steal_pct)이나 기존 ctx.cpu_high(85% 이상 2회)를 쓴다.
- 반례 테스트: 배포 직후 5xx failure + peak CPU 96% → 코드/배포 판정 유지.

## 중간
1. DB 반례: kind=slow, slow_rule=relative, db_slow=true, 감지 CPU 30%인데 peak 96%이거나 steal 30%·CPU 20% → DB 판정·EXPLAIN 유지. 기존 테스트 [20,30]→resource 기대를 이 기준에 맞게 바꿔라.
2. 제목의 "요청량 급증"은 평소 대비 요청 배수 3 이상일 때만. 요청량 1배 + 배포 직후 CPU 100%(코드 회귀)는 "서버 CPU 포화"로 부르고 CPU 증설을 첫 선택지로 권하지 말고 최근 배포 코드 확인을 함께 안내.
3. Monitor.tsx:573-574 "배포 없음" 판단은 감지 시각이 아니라 **사건 시작(onset, 첫 느린 구간 또는 stall_at 등)** 기준으로. 같은 버전으로 되돌린 배포는 first_seen_at으로 못 보니, 확신이 없으면 "배포 없음" 대신 "최근 버전 변경 기록 없음"처럼 약하게. issue-prompt.ts:175의 commitRange 대체는 과부하(slow) 요청문에만 적용, silent 등 다른 kind는 기존대로.

## 낮음 (같이 처리)
- stall에 CPU 95% 이상이어도 스레드 덤프 판단 순서 유지(위 높음 수정으로 해결되는지 확인).
- issue-prompt.ts:311 "하나만 고치면 됨" → "같은 원인이라 기능별로 따로 고칠 필요 없음"으로, 그리고 데이터 블록 밖(판단 쪽)으로 옮겨라.
- issue-prompt.ts:265 평균 189ms를 평소 중앙값과 비교한 배수는 지표가 다르니 "평소 중앙값 55ms, 지금 대기 포함 평균 189ms"처럼 나란히 적고 배수는 빼라.
- 요청 줄의 "스레드 풀" 표현이 스레드를 늘리라는 뜻으로 읽히지 않게.

## 보고
`orca orchestration worker_done`: 고친 파일:줄, 추가 반례 테스트(수정 전 실패 확인), 장소 요청문 스냅샷 차이, CI.
