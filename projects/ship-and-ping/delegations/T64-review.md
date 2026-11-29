# 쉽앤핑 T64 검수 — PR #60 최신 iOS 설치 안내 (Codex 다른 세션, 코드 수정 금지)

너는 검수 에이전트(Codex)다. **코드를 고치지 말고 지적만** 한다. PR: https://github.com/ship-and-ping/ship-and-ping-backend/pull/60 (브랜치 fix/T64-ios26-share). 지시문 `prompts/tasks/T64.md`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹은 로컬, 나머지 `gh pr checks 60`.
## 볼 것
1. iPhone Safari 안내가 '••• → 공유 → 홈 화면에 추가 → 추가' 순이고, iOS 18 이하(공유 버튼이 바로 보임)도 헷갈리지 않는지. 다른 기기 분기(메일 내장 브라우저·Android·PC·standalone) 회귀 없음.
2. HTML·텍스트 메일 문구가 화면과 같고 링크·토큰 없음 유지.
3. 그림이 직접 그린 SVG(애플 아이콘 복사 아님), 390px·다크·200%·reduced-motion, 캡처가 수정을 보여 주는지(`docs/design/qa/install-onboarding/`).
## 보고
`orca orchestration worker_done`: 결론(높음 없으면 통과), 지적, CI. PR 댓글 금지.
