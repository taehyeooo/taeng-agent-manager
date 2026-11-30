# 쉽앤핑 T71 검수 — PR #66 과부하 요청문 (Claude 교차 검수, 코드 수정 금지)

너는 검수 에이전트(Claude Code)다. 구현은 Codex. **지적만** 한다. PR: https://github.com/ship-and-ping/ship-and-ping-backend/pull/66. 셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 파일은 Read 도구로. CI는 `gh pr checks 66`. 로컬 빌드·테스트는 돌리지 말고 CI를 본다. PR 댓글 금지.

## 배경
Trova 300명 부하에서 과부하 문제 3건이 맞게 열렸지만 요청문이 "DB 지연으로 보여요 · 확신 보통"과 EXPLAIN·인덱스·git diff를 지시해 원인(요청량 146배 + CPU 100%·steal 76%·처리 전 대기 54~72%, 코드 변경 없음)을 잘못 짚었다. T71은 web/src/incident-diagnosis.ts·issue-prompt.ts·Monitor.tsx·monitor-data.ts를 고쳤다.

## 볼 것
1. 스냅샷(web/src/__snapshots__/issue-prompt.test.ts.snap)의 장소 목록 요청문 전문을 **처음 보는 AI 입장**에서 읽어라: 첫 판단이 용량·과부하인가, DB·인덱스·코드 diff로 끌려가지 않는가, 코드 밖 선택지(CPU 증설·요청 제한·캐시·빠른 거절)와 출처 집중 확인이 있는가, 대기 포함 시간이 보이는가, 같은 원인 묶음 표시, 퍼센트 정수, "사건 중이면" 조건. 빠지거나 오도하는 문장을 인용해 지적.
2. 과부하 우선 판정 조건(incident-diagnosis.ts:30 부근)이 CPU 정상·진짜 DB 지연 사례를 과부하로 잘못 바꾸지 않는지(반례 제시).
3. 배포 확인(Monitor.tsx:573)이 "사건 전후 배포 없음"을 맞게 판단하는지 — 버전 첫 기록 시각 기준, 시간대·경계.
4. "개설 때 분당" 생략 결정이 다른 종류 요청문(실패·느림·멈춤)의 분당 비교 문구를 깨지 않는지.
5. 다른 요청문 스냅샷 변경이 의도한 것뿐인지, 6000자 상한, 보안(데이터 블록 밖으로 앱 문자열이 새지 않는지).
## 보고
`orca orchestration worker_done`: 결론(높음 없으면 통과), 지적(심각도·파일:줄), 장소 요청문에 대한 한 줄 평가, CI.
