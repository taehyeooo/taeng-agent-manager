# 쉽앤핑 T48 검수 — PR #45 발표용 화면 + Grafana식 대시보드·새로고침 (Codex 다른 세션, 코드 수정 금지)

PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/45 (브랜치 feat/T48-demo-insights, T46 위), 지시문 `prompts/tasks/T48.md`·위임 로그의 T48b. Windows라 cargo 불가 — Rust·DB는 `gh pr checks 45`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹은 로컬 실행해 직접 본다.

## 볼 것
1. 정확성: 평소 범위 띠(평소 p50~p95), 만족도 %(평소 p95 이하 비율, 경계), 업데이트 후 빨라짐/느려짐(성공 10건 이상, ±10% 비슷함), Stat 패널 숫자가 API 실데이터와 일치, 새 RPC 권한(앱 주인만, 다른 사용자 앱 조회 불가 — DB 테스트).
2. 상호작용: 공유 십자선(패널 간 같은 시각), 툴팁 값, 키보드 좌우·Esc, 터치 끌기·↑↓ 스크롤·핀치, reduced-motion, **모바일 툴팁이 범례를 가리는 문제**(작업자 자진 보고) 심각도 판단.
3. 새로고침: 수동(중복 방지·회전), 자동(끔/30초/1분/5분, 기본 1분), 탭 숨김 멈춤, 실패 시 기존 화면 유지, '마지막 갱신' 문구, 요청 폭주(여러 탭·여러 패널) 없음.
4. **완성도**: `docs/design/qa/demo-insights/`의 Grafana 레퍼런스|이전|구현 비교를 열어 Grafana 느낌이 나는지, 어색한 간격·정렬·잘림·겹침을 구체적으로. 로고·브랜드 복사 없음.
5. 판정·수집 미변경, 비밀값 없음, dangerouslySetInnerHTML 없음.

## 보고
worker_done: 결론(통과/미통과), 지적(심각도·파일:줄·재현), 완성도 의견 3줄. PR 댓글 금지.
