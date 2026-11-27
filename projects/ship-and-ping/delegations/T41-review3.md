# 쉽앤핑 T41 재검수 — PR #38 사용 흐름 그래프·왼쪽 메뉴 고정 (Codex 다른 세션, 코드 수정 금지)

너는 검수 에이전트(Codex)다. **코드를 고치지 말고 지적만** 한다. PR: https://github.com/ship-and-ping/ship-and-ping-backend/pull/38 (브랜치 fix/T41-usage-chart). 지시문: 레포 `prompts/tasks/T41.md`.
명령은 경로를 그대로 하나씩, 파일은 Read 도구로. Windows라 cargo 실행은 막힘 — Rust·DB 결과는 `gh pr checks 38`로 확인.

## 볼 것 (4관점)
1. 정확성: 사용·실패 막대와 걸린 시간 선 분리, 빈 시간 0 채움, 데이터 없는 구간 선 끊김, 축 눈금(24시간·7일), 툴팁(마우스·키보드), 적은 데이터 안내, 실패 몰림 요약 문구의 계산, 양 그림 잘림, 1024px 이상 왼쪽 메뉴 sticky·390px 배치 유지.
2. 테스트: monitor.test.tsx가 위 동작을 실제로 고정하는지.
3. 보안: 툴팁·요약에 들어가는 값이 문자열 렌더링(dangerouslySetInnerHTML 없음), 비밀값 커밋 없음.
4. 규칙: app.css 미수정, 외부 차트 라이브러리 추가 없음, API·DB 미변경, 쉽앤핑 토큰 색만, reduced-motion·색약(색 외 구분) 고려. 전/후 캡처를 직접 열어 그래프가 한눈에 읽히는지 판단.

## 보고
`orca orchestration worker_done`(또는 send)으로: 결론(통과/미통과), 지적 목록(심각도·파일:줄·이유·재현), CI 결과. PR에 댓글 쓰지 않는다.

## 재검수 (3차)
2차 지적 3건(↑↓ 스크롤 허용, pan-y pinch-zoom, 문서 Escape로 마우스 툴팁 닫기)이 a5acf55·1d62dd5에서 고쳐졌는지, main 병합 회귀가 없는지만 좁게 확인한다.
