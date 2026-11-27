# 쉽앤핑 T51 재검수 — PR #47 요청문 복사 위치·버전 표시·버전 규칙 (Codex 다른 세션, 코드 수정 금지)

PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/47 (브랜치 fix/T51-copy-and-version), 지시문 `prompts/tasks/T51.md`. Windows라 cargo 불가 — Rust는 `gh pr checks 47`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹은 로컬 실행해 확인.

## 재검수 (2차 — 허용 목록 방식 기준)
매니저 결정으로 버전 표시를 허용 목록(짧은 커밋 7~12 hex, 정확히 40 hex→앞 7자, semver, ISO 날짜·시각, ISO+UUID v4, 숫자 빌드 번호)만 표시·나머지 전부 가림으로 바꿨다. a2464fd에서: 1차 표의 모든 키 사례(sk_/pk_/rk_/sb_secret_/sb_publishable_/ghp_/AKIA/ASIA/JWT/sp_pub_/sp_srv_/40자 혼합 base64/41·64 hex/32자 base64 패딩/v1AKIA…/접두사 없는 32 hex)가 화면·요청문·메일 세 경로 모두 가려지는지 직접 시험, 허용 형식의 정규식이 전체 일치(앵커)인지, 웹·Worker 규칙이 같은지, 문제별 복사 버튼. 허용 목록에 키가 끼어들 수 있는 경우(예: 7~12 hex 키)를 판단해 의견. `gh pr checks 47`.

## 보고
worker_done: 결론(통과/미통과), 남은 지적. PR 댓글 금지.
