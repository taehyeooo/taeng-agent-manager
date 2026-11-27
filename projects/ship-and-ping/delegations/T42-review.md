# 쉽앤핑 T42 검수 — PR #41 대시보드 B안 구현 (Codex 다른 세션, 코드 수정 금지)

너는 검수 에이전트(Codex)다. **코드를 고치지 말고 지적만.** PR: https://github.com/ship-and-ping/ship-and-ping-backend/pull/41 (브랜치 fix/T42-dashboard-b). 지시문 `prompts/tasks/T42.md`, 결과 `docs/design/qa/dashboard-b/README.md`.
명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹은 로컬에서 실행해 직접 본다.

## 볼 것
1. 정확성: 앱 홈 상태 요약(열린 문제 수와 실패 건수 단위 분리), 기능 상세 점선 가로 눈금 3~5개·nice tick·단일 시리즈 범례 제거·모순 문구 정리, 문제 화면 맨 위 요청문 복사(키 미포함 유지), 알림 설정 순서(푸시 자리 '곧 제공'), 정상/문제/기록 적음/로딩/오류 상태. 실데이터 경로(API 응답 형태)와 연결이 맞는지 — 시안용 예시 데이터가 남아 있지 않은지.
2. 접근성: 390px 한 열·하단 버튼이 내용 가리지 않음, 키보드·초점·화면 읽기, 대비, reduced-motion, 다크 모드.
3. **완성도**: `docs/design/qa/dashboard-b/`의 '레퍼런스 | 시안 | 구현' 3단 비교를 직접 열어 시안 수준인지, 어색한 간격·정렬·잘림·겹침을 구체적으로.
4. 보안·규칙: 요청문에 키·비밀값 없음, dangerouslySetInnerHTML 없음, 소개 페이지(Landing) 미수정, API·DB 미변경, 비밀값 커밋 없음. `gh pr checks 41`.

## 보고
worker_done: 결론(통과/미통과), 지적(심각도·파일:줄·재현), 완성도 의견 3줄. PR 댓글 금지.
