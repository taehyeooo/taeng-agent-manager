# 쉽앤핑 T44 검수 — PR #42 소개 페이지 회원가입 버튼 (Codex 다른 세션, 코드 수정 금지, 좁게)

PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/42 (브랜치 fix/T44-landing-signup), 지시문 `prompts/tasks/T44.md`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹은 로컬 실행해 직접 본다.

확인: '무료로 시작' 문구가 소개 페이지에 남지 않음, 헤더 [로그인][회원가입] 경로(/login, /signup)·주/보조 구분, 390px 헤더 한 줄·44px·로고 겹침 없음, 히어로·하단 고정 버튼 '회원가입'과 중복 숨김 동작, 키보드 초점·화면 읽기, 밝은·어두운 대비, 로그인 상태에서 `/`가 그대로 /apps로 가는지, 다른 파일 미수정, `gh pr checks 42`.

보고: worker_done에 결론(통과/미통과)과 지적(파일:줄·재현). PR 댓글 금지.
