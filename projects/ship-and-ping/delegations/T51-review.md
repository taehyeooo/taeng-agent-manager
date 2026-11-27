# 쉽앤핑 T51 검수 — PR #47 요청문 복사 위치·버전 표시·버전 규칙 (Codex 다른 세션, 코드 수정 금지)

PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/47 (브랜치 fix/T51-copy-and-version), 지시문 `prompts/tasks/T51.md`. Windows라 cargo 불가 — Rust는 `gh pr checks 47`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹은 로컬 실행해 확인.

## 볼 것
1. **보안(가장 중요)**: 버전 가림 규칙 완화가 진짜 비밀값을 노출하지 않는지 — 키 접두사(sk_, pk_, sb_, ghp_, AKIA 등), JWT, 긴 base64·hex 토큰, 쉽앤핑 앱 키 형식이 여전히 가려지는지 표로 확인. 커밋 해시(7~40 hex)와 API 키 hex가 구분되는지(40자 초과·접두사 등). 화면·메일·요청문이 같은 함수를 쓰는지.
2. 복사 버튼: 앱 홈 문제 카드·기능 상세 문제 줄의 복사 내용이 문제 상세와 동일, 키 미포함, 여러 문제일 때 각자 자기 요청문, 3단계 안내 문구, 390px 하단 버튼.
3. 연결·키 교체 요청문의 app_version 안내 문구 정확, 문서 일치.
4. 테스트·변형 검사, 비밀값 커밋 없음. `gh pr checks 47`.

## 보고
worker_done: 결론(통과/미통과), 지적(심각도·파일:줄·재현). PR 댓글 금지.
