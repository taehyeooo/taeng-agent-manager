# 쉽앤핑 T62 검수 — PR #57 검수 후속 묶음 (Codex 다른 세션, 코드 수정 금지)

너는 검수 에이전트(Codex)다. **코드를 고치지 말고 지적만** 한다. PR: https://github.com/ship-and-ping/ship-and-ping-backend/pull/57 (브랜치 fix/T62-followups). 지시문 `prompts/tasks/T62.md`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹은 로컬, Rust·DB는 `gh pr checks 57`.

## 볼 것
1. MCP get_incident silent evidence에 실제 끊긴 시간·감지 시각이 들어가는지(12:00:45 수신·12:15:45 감지 → 15분), 다른 종류 사건 회귀 없음, 가림 유지.
2. 프로필 분절형 무작위 값 거부(`a8Kd 9fQ2 xL7p ...` 류 여러 변형 직접 시도)와 정상 이름 허용(PyTorch·TensorFlow·NestJS·Socket.IO·spring-boot-starter-web·google-cloud-storage·Django REST framework 등 50개 이상) — Worker·DB 같은 결과.
3. 동시 수집 쓰기를 커밋한 상태의 evaluate_all 반복 시간 테스트가 실제로 그 조건을 재는지(롤백 아님), 8초 안.
4. 마이그레이션 새 파일만·권한(service_role/owner, search_path=''), 운영에 이미 적용된 0054~0059 함수를 바꾸면 그 영향.

## 보고
`orca orchestration worker_done`: 결론(높음 없으면 통과), 지적(심각도·파일:줄·재현), CI. PR 댓글 금지.
