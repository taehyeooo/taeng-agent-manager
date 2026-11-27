# 쉽앤핑 T43 재검수 — PR #40 소개 페이지 리뉴얼 (Codex 다른 세션, 코드 수정 금지)

너는 검수 에이전트(Codex)다. **코드를 고치지 말고 지적만.** PR: https://github.com/ship-and-ping/ship-and-ping-backend/pull/40 (브랜치 design/T43-landing). 지시문 `prompts/tasks/T43.md`, 결과 `docs/design/qa/landing-2026-11-27/README.md`.
명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹은 로컬에서 실행해 직접 본다.

## 재검수 (2차, 좁게)
1차 지적 3건(web/src/styles/landing.css:69 다크 대비, web/src/Landing.tsx:67 알림 예시 링크 오연결, FAQ 라벨·제목 붙음)이 커밋 de6ebed에서 고쳐졌는지와 새 회귀만 확인. `gh pr checks 40`.

## 보고
worker_done: 결론(통과/미통과), 남은 지적. PR 댓글 금지.
