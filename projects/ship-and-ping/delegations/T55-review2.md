# 쉽앤핑 T55 재검수 — PR #49 (f7f971e) 문제 종류·종류별 요청문 (Codex 다른 세션, 코드 수정 금지)

너는 검수 에이전트(Codex)다. **코드를 고치지 말고 지적만** 한다. PR: https://github.com/ship-and-ping/ship-and-ping-backend/pull/49 (브랜치 feat/T55-incident-types). 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹은 로컬, Rust·DB는 `gh pr checks 49`.
이전 검수에서 나머지는 확인됐으니 **아래 수정분과 회귀만** 본다(최신 main 병합 포함 — 병합으로 깨진 곳).

## 이전 지적 (재현으로 고쳐졌는지)
- [높음] issue-prompt.ts:90 k6 확인: 로컬/스테이징만, 단계적 증가, thresholds+abortOnFail 자동 중단, GET만 재생(DELETE 등 금지), 운영 금지 문장
- 401·403 이름·메시지 없어도 ⑦ 근거 / HTTP_500+LookupError에서 클래스 우선 ③ / 내부 DB 시간 초과 1건으로 ④ 금지(외부 근거 필요) / 시각형 버전에서 ② 낮은 확신 / silent 해결 문구 / 주 기능 이름 지시형 문구 가림

## 보고
`orca orchestration worker_done`: 결론, 지적(심각도·파일:줄·재현), CI. PR 댓글 금지.
