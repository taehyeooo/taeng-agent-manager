# 쉽앤핑 T53 검수 — PR #58 요청량이 줄어든 해결 구분 (Codex 다른 세션, 코드 수정 금지)

너는 검수 에이전트(Codex)다. **코드를 고치지 말고 지적만** 한다. PR: https://github.com/ship-and-ping/ship-and-ping-backend/pull/58 (브랜치 feat/T53-resolve-volume). 지시문 `prompts/tasks/T53.md`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹은 로컬, Rust·DB는 `gh pr checks 58`.

## 볼 것 (4관점)
1. 정확성: 개설 때 분당 요청 저장, 해결 후보 때 최근 10분 요청이 개설의 20% 미만이면 '해결' 보류(조용해짐/확인 필요) + 알림 문구, 50% 이상 회복 후 새 정상 5회면 진짜 해결, 저빈도(개설 분당 2건 미만) 생략. 운영 중인 T59(대기 시간·멈춤·개설 기준선 고정)·T54 silent·quiet 2시간 종료와 상호작용, 보류 중인 사건이 영영 안 닫히는 경우(트래픽이 영원히 안 돌아오면?) 처리, 알림 폭주 없음.
2. 테스트: 부하 감소 거짓 해결 재현·회복 후 해결·저빈도 생략이 실제 값으로 고정되는지, 변형 검사.
3. 보안: 마이그레이션 새 파일만, 권한(service_role/owner, search_path=''), 운영에 적용된 evaluate_all 교체 시 T59의 앱별 예외 격리·jit off 설정 유지.
4. 규칙: 문제 상세·AI 요청문·MCP check_resolution 표시 일관.

## 보고
`orca orchestration worker_done`: 결론(높음 없으면 통과), 지적(심각도·파일:줄·재현), CI. PR 댓글 금지.
