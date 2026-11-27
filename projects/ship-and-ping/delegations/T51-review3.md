# 쉽앤핑 T51 3차 재검수 — PR #47 요청문 복사 위치·버전 표시·버전 규칙 (Codex 다른 세션, 코드 수정 금지)

PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/47 (브랜치 fix/T51-copy-and-version), 지시문 `prompts/tasks/T51.md`. Windows라 cargo 불가 — Rust는 `gh pr checks 47`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹은 로컬 실행해 확인.

## 재검수 (3차, 아주 좁게)
93737f2에서: 숫자만 10~12자리(전화번호 형태) 가림, semver 접미부가 소문자 표준(-alpha/beta/rc/dev/pre/build[.n], +빌드번호)만 허용되어 v1.0.0-AKIA… 가림, 1.2.3-rc.1·1a2b3c4 표시, 웹·Worker 동일, 명세서 옛 규칙 정리. 7~12자 혼합 hex 키는 수용된 한계(지적 금지). `gh pr checks 47`.

## 보고
worker_done: 결론(통과/미통과), 남은 지적. PR 댓글 금지.
