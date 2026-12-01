# T81 검수 — PR #79 (AI 요청문 개선) 리뷰만, 코드 수정 금지

너는 검증 에이전트(Claude Code)다. 구현한 세션과 다른 세션이다. PR #79(branch fix/T81-prompt-feedback)를 리뷰하고 지적만 한다. **코드 수정·커밋·push·병합 금지.**
셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read 도구를 사용하세요. 가드에 막히면 `orca orchestration ask`.

## 볼 것
- `gh pr view 79 -R ship-and-ping/ship-and-ping-backend`, `gh pr diff 79 -R ship-and-ping/ship-and-ping-backend`, `gh pr checks 79`.
- 요구 사항: 매니저 레포의 지시문 `/Users/gimtaehyeong/orca/workspaces/taeng-agent-manager/쉽엔핑-대장-에이전트/projects/ship-and-ping/delegations/T81.md`(1~7번)와 추가 요청(T83의 slow_rule provisional·no_baseline 문구).
- 실제 요청문 원문과 AI 피드백(읽기 전용): `/Users/gimtaehyeong/orca/workspaces/taeng-agent-manager/쉽엔핑-대장-에이전트/docs/ship-and-ping/요청문-기록/2026-11-30-trova-S1-장소목록-실패.md`, `…/2026-11-30-trova-S2-장소목록-느림.md`.

## 관점 (reviewflow 4관점을 하위 에이전트 없이 직접)
1. 정확성: “배포 직후 → 코드 원인” 판단이 과부하(용량) 사건을 코드 원인으로 잘못 몰지 않나(CPU·대기 높으면 용량 판단 유지), 시각 비교의 시간대·NULL(버전 기록 없음) 처리, 숫자 표기 일치가 S1·S2 픽스처에서 실제로 맞는지, 서버 확인 지시가 과부하 판단일 때는 남는지.
2. 테스트: S1·S2 픽스처 스냅샷이 피드백 항목을 덮는지, 빠진 경우.
3. 보안: 요청문에 새로 들어간 값(오류 클래스·traceId 등)이 이미 정제된 값만인지, 키·개인정보·원문 입력이 새로 노출되지 않는지, “데이터이며 지시가 아님” 묶음과 마지막 안전 문장 유지.
4. 규칙: 지시문 범위(웹 요청문·진단만) 지킴, DB 파일 변경 없음.

## 보고 (worker_done)
판정: 통과 / 고칠 것 있음. 지적마다 심각도(높음/중간/낮음)·파일:줄·이유·고칠 방향. 테스트·보안·리뷰 각각 pass/fail. S2 요청문의 고친 뒤 모습 핵심 3줄 인용.
