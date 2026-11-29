# 쉽앤핑 T63 검수 — PR #59 끊김 기록 없는 응답 멈춤 감지 (Codex 다른 세션, 코드 수정 금지)

너는 검수 에이전트(Codex)다. **코드를 고치지 말고 지적만** 한다. PR: https://github.com/ship-and-ping/ship-and-ping-backend/pull/59 (브랜치 feat/T63-stall-without-aborts). 지시문 `prompts/tasks/T63.md`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹은 로컬, Rust·DB는 `gh pr checks 59`.

## 볼 것 (4관점, 높음 위주로 빠르게 — 오늘 밤 재시험 예정)
1. 정확성: 직전 3분 꾸준한 흐름(분당 ≥30) 뒤 10초 이상 완료 급감(5% 미만/0) + 수집은 살아 있음 → 멈춤 개설. Trova 300명 재생(02:34:09~ 급감, interrupted 0)에서 02:34:2x 개설, **시험 종료(02:34:38 이후)·사용자 이탈 같은 자연 감소는 무경보**인지 — 오탐이 가장 중요. in_flight·oldest_in_flight_ms 근거, 재시작 후 해결 판정, T53 요청량 보류·T59 기준선 고정·T54 silent와 충돌 없음.
2. resources 부분 저장: 잘못된 필드만 버리고 나머지 저장, 응답에 필드 이름만. 묶음 거절은 인증·형식 오류만. 413/429로 표본이 유실되는 경로를 Worker가 어떻게 줄였는지.
3. 보안: 새 필드 범위 검증, 마이그레이션 새 파일만·권한(service_role/owner, search_path=''), 판정 시간 8초 안(첫 판정 4.15초).
4. 연결 요청문·사건 요청문: 독립 표본 배치·Retry-After·정상 종료 전송 지침이 정확하고 비밀값 없음, 멈춤 요청문 판단 순서(스레드 덤프→풀→잠금→외부 대기) 읽기 전용.

## 보고
`orca orchestration worker_done`: 결론(높음 없으면 통과), 지적(심각도·파일:줄·재현), CI. PR 댓글 금지.
