# 쉽앤핑 T74 검수 — PR #70 대시보드·요청문 묶음 (Claude 교차 검수, 코드 수정 금지)

너는 검수 에이전트(Claude Code)다. 구현은 Codex. 지적만 한다. PR: https://github.com/ship-and-ping/ship-and-ping-backend/pull/70 (427436f). 셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 파일은 Read 도구로. CI `gh pr checks 70`. 로컬 빌드 금지. PR 댓글 금지.
범위: A 대시보드(PC 빈 영역·과부하 카드 지표·390px 탭 넘침·하단 고정 버튼 가림, docs/design/qa/T74 전후 캡처), B T71 후속(급증 아닌 과부하+배포없음 분기, CPU 반올림, failure+stall 반례, onset·3배 경계 테스트, baseline 0 가드), C 외부 확인 문구(external_recovered 규칙 표시, external_partial_stall 출처 단언), D Trova 피드백(D1 용량이면 코드 수정 불필요·사람 결정/코드 후보 분리, D2 앱 분당 배수 계산 창 교체 — 감지 후 첫 완전한 5분, D3 같은 통계 비교, D4 수집 값 기준·없으면 보고, D5 k6 JSON 데이터 블록 밖), E 과부하 해결 두 규칙 문구.
특히: PR 본문의 장소 목록 요청문 전문을 처음 보는 AI 입장에서 읽고 (1) 용량 원인을 바로 판단하는가 (2) 사람이 정할 증설을 AI가 직접 하려 들지 않는가 (3) 숫자가 실측(장소 분당 약 3,900, 전체 약 6,500, CPU 100%, steal 76%)과 모순 없는가. D2의 "감지 후 첫 완전한 5분"이 부하가 짧게 끝난 사건(5분 미만)에서 평소 구간을 섞지 않는지 반례.
보고: `orca orchestration worker_done` — 결론(높음 없으면 통과), 지적(심각도·파일:줄), 요청문 한 줄 평가, CI.
