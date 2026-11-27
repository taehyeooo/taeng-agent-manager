# 쉽앤핑 T40 재검수 — PR #37 알림 메일 (Codex 다른 세션, 코드 수정 금지)

너는 검수 에이전트(Codex)다. **코드를 고치지 말고 지적만** 한다. PR: https://github.com/ship-and-ping/ship-and-ping-backend/pull/37 (브랜치 feat/T40-alert-mail). 지시문: 레포 `prompts/tasks/T40.md`.
명령은 경로를 그대로 하나씩, 파일은 Read 도구로. Windows라 cargo 실행은 막힘 — Rust·DB 결과는 `gh pr checks 37`로 확인.

## 볼 것 (4관점)
1. 정확성: 제목 4종+다이제스트, 앱 이름 없을 때 기존 제목, text·html 둘 다 전송, 다이제스트 목록, 링크가 WEB_ORIGIN 기준.
2. 테스트: 이스케이프·제어문자·길이 자르기·기타 설명·payload 테스트가 실제 동작을 고정하는지.
3. **보안**: 메일 HTML에 들어가는 모든 사용자 값(앱 이름·기능 이름·버전·지표) 이스케이프, 제목 헤더 주입(줄바꿈) 차단, 링크 조작 불가, 마이그레이션 `20261127000100_claim_app_name.sql`의 권한(service_role만, security definer search_path=''), 다른 사용자 앱 이름 노출 가능성, 비밀값 커밋 여부.
4. 규칙: 판정 로직(evaluate_all) 미변경, 기존 마이그레이션 파일 미수정, 슬랙 메시지 변경 범위.

## 보고
`orca orchestration worker_done`(또는 send)으로: 결론(통과/미통과), 지적 목록(심각도·파일:줄·이유·재현), CI 결과. PR에 댓글 쓰지 않는다.

## 재검수 (2차)
1차 지적 3건(기타 묶음을 이름으로 판단, 다이제스트 이스케이프 테스트, CRLF 스냅샷)이 커밋 24a0869·d7a0935·0b1d018에서 제대로 고쳐졌는지, 새 마이그레이션 `20261127000200_claim_feature_overflow.sql`(권한 service_role만, search_path='', 다른 앱 데이터 노출 없음, 앞 마이그레이션 000100과 순서·함수 시그니처 충돌 없음)을 확인한다.
