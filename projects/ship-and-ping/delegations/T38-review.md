# 쉽앤핑 T38 검증 — 기능 지도 이름 바로 적용 (다른 Codex 세션)

너는 검증 에이전트(Codex, 구현과 다른 세션)다. **고치지 않는다. 지적만 한다.** 커밋·push·머지·PR 댓글 금지. 테스트 재실행 없이 CI(7개 통과) 근거.
대상: PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/35 (브랜치 `feat/T38-feature-map-auto-apply`), 지시문 `prompts/tasks/T38.md`.
명령은 경로를 그대로 하나씩(셸 변수·명령 치환·인터프리터 한 줄 실행 금지), 파일은 Read 도구로.

## 볼 것 (짧게)
1. 사용자가 고친 이름(confirmed)을 어떤 경로로도 덮어쓰지 않는지(새 기능 지도, 백필, 첫 기록 적용).
2. 다른 앱의 기능 지도가 섞이지 않는지(app_id 범위), 이름 정제·40자·지시 문장 막기·표시 안전 규칙 통과 후에만 적용.
3. 마이그레이션 `20261126500000_feature_map_names.sql`: 운영(20261126400000까지 적용됨)에 적용해도 안전한지, 백필 범위(`name_source='route'`만), 권한·search_path, 되돌릴 수 없는 변경 여부.
4. 베타 정원·feature 생성 경로에 성능 문제(기능 지도 104개 일괄 처리)나 잠금 위험이 없는지.
## 보고 (한국어, 짧게)
판정 tests/review/security pass·fail · 높음·중간 지적만(파일:줄) · 마이그레이션 의견.
