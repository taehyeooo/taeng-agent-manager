# T78 병합 전 수정 (같은 브랜치 fix/T78-prompt-evidence, PR #74, 머지 금지)

너는 작업 에이전트(Claude Code)다. PR #74를 이어서 고친다. 셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read·Write 도구를 사용하세요. 반례 먼저(CI 실패 확인) → 수정 → 웹 테스트·린트·빌드 → 일반 push → `gh pr checks 74` → worker_done. 로컬 Docker 금지. **PR 병합 금지.** 커밋 메시지는 heredoc 대신 Write 도구로 파일에 쓰고 `git commit -F <파일>`.
## 중간 (중요) 010500:128-131,137
rpm_snapshot이 evaluate_silence **맨 앞**에서 실행돼, 오류가 나면 기록 끊김 판정과 request_flow_seconds 삭제까지 멈춘다. 그리고 감지+4.5~7분(cron 2~3회)에만 찍혀 그 사이 실패하면 다시 안 찍힌다.
- 스냅샷을 begin … exception when others then raise warning … end 블록으로 분리해, 실패해도 evaluate_silence 나머지는 계속 돈다.
- 창을 넓혀 flow가 지워지기 전(12분)까지 아직 없으면 매 실행마다 다시 시도(조건 not ? rpm_snapshot 유지, 덮어쓰기 없음).
- 반례 테스트: 스냅샷 함수가 오류를 내도 evaluate_silence가 끊김 판정과 flow 삭제를 계속함, 첫 시도 실패 뒤 다음 실행에서 저장됨.
## 낮음
- issue-prompt.ts:153 "감지 직후 값이라 몇 분 뒤 바뀔 수 있음" 안내를 감지 후 12분 안의 사건에만(이미 지난 사건·스냅샷 없는 옛 사건에는 "이미 바뀐 뒤의 값일 수 있음"처럼 사실대로).
- incident-diagnosis.ts:36,40 rpm_floor=true(최소값)이고 30 미만이면 "급증 아님" 단정 대신 "최소 N건 — 실제는 더 많을 수 있음".
- 010500:44-46,86-87 5분 버킷이 아직 차는 중이면 그 값을 스냅샷에 고정하지 말고 다음 실행까지 기다림.
- issue-prompt.ts:388 aborted 안내를 연결 방식별로: 서버 계측(with-server)은 "연결 끊김 또는 서버 종료 마감", 브라우저 전용은 "브라우저 쪽 중단(페이지 이동·취소)".
보고: worker_done에 바꾼 줄, 반례(수정 전 실패), CI.
