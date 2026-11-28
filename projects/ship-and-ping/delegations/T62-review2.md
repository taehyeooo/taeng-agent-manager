# 쉽앤핑 T62 재검수 — PR #57 (00d2c10) 프로필 이름 규칙·400 필드명 (Codex 다른 세션, 코드 수정 금지)

너는 검수 에이전트(Codex)다. **코드를 고치지 말고 지적만** 한다. PR: https://github.com/ship-and-ping/ship-and-ping-backend/pull/57 (브랜치 fix/T62-followups). 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. Rust·DB는 `gh pr checks 57`. 이전 검수에서 나머지(silent 근거·성능 테스트)는 확인됐다. **이번 수정분만** 본다.
1. 운영에서 거절된 '"Grafana에서 서버 지표 확인"'과 Trova 프로필 전체가 통과하는지(Worker·DB 같은 결과), 영문+한글 조사(Grafana에서, JAR를, Spring으로, API가) 허용.
2. 'AWS EC2 IPv6 IMDSv2' 허용, 숫자 없는 5자 조각 포함 합성 17자 분절형 토큰 거부, 기존 자격증명 거부 사례 전부 유지 — 직접 우회 몇 가지 더 시도(조사 붙인 토큰 'sk_live_abcd1234에서' 등).
3. /v1/profile 400 응답에 거부 필드명만(값 원문·패턴 힌트 없음), 응답으로 규칙을 역추적해 우회하기 쉬워지지 않는지.
4. 새 마이그레이션 파일 안에서 수정, 권한 유지.

## 보고
`orca orchestration worker_done`: 결론(높음 없으면 통과), 지적, CI. PR 댓글 금지.
