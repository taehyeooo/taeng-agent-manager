# 쉽앤핑 T71 2차 검수 — PR #66 (23e9e62) (Claude 교차 검수, 코드 수정 금지)

너는 검수 에이전트(Claude Code)다. 구현은 Codex. **지적만** 한다. PR: https://github.com/ship-and-ping/ship-and-ping-backend/pull/66. 셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 파일은 Read 도구로. CI는 `gh pr checks 66`. 로컬 빌드·테스트는 돌리지 말고 CI를 본다. PR 댓글 금지.
1차 검수 지적과 1차 수정(23e9e62)만 본다:
- 높음: 과부하 우선 판정이 kind 무관·peaks(사건 구간 최대) 사용 → 수정: 감지 시점 느림 사건에 한정(incident-diagnosis.ts:30). 배포 직후 5xx failure + peak CPU 96%, stall + CPU 95%가 기존 판정(코드/배포, 스레드 덤프)을 유지하는지.
- 중간: DB 반례(slow relative·db_slow·감지 CPU 30%·peak 96% 또는 steal 30%·CPU 20%) → DB 판정·EXPLAIN 유지? "요청량 급증" 제목이 배수 3 이상일 때만? 요청량 1배 + CPU 100%면 CPU 증설을 첫 선택지로 권하지 않고 최근 배포 확인을 안내? 배포 없음 판단이 onset 기준(Monitor.tsx:542, monitor-data.ts:51)이고, 확신 없으면 약한 표현? commitRange 대체가 과부하 slow에만?
- 낮음: "하나만 고치면 됨" 문구·위치(데이터 블록 밖), 평균과 중앙값 배수 제거(병기), "스레드 풀" 표현.
- 장소 목록 스냅샷(__snapshots__/issue-prompt.test.ts.snap:5)을 처음 보는 AI 입장에서 다시 읽고 여전히 용량 문제로 바로 판단하게 하는지 한 줄 평가.
- 새 반례 6개(issue-prompt.test.ts:276)가 의미 있는 단언인지.
보고: `orca orchestration worker_done` — 결론(높음 없으면 통과), 지적(심각도·파일:줄), CI.
