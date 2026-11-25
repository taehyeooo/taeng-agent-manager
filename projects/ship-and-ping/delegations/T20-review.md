# 쉽앤핑 T20(D6) 검증 — 디자인 QA·모션 PR 교차 검수 (구현은 Codex)

너는 검증 에이전트다. **코드를 고치지 않는다. 지적만 한다.** 커밋·push·머지·PR 댓글 금지.

대상: PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/17 (브랜치 `design/D6-ui-ux-qa`, 커밋 78a3d12·88c9feb)
기준: `docs/design-system.md`, `docs/monitoring-service-ux.md`, `docs/design/final/`, 기능명세서 6.0(요청문 안전)·S0~S9, 지시문 `prompts/tasks/D6.md`(1차·2차), QA 보고서 `docs/design/qa/2026-11-26-qa.md`, 비교 페이지 `docs/design/qa/index.html`

## 명령 규칙
셸 변수·명령 치환·heredoc·인터프리터 한 줄 실행·`>` 리다이렉트 금지. 경로를 그대로, 읽기는 Read, 검색은 Grep. `npm` 테스트·빌드는 다시 돌리지 않고 CI 결과(web·docs·secrets 통과)를 근거로. 막히면 `orca orchestration ask`.

## 할 일
1. `/reviewflow:review`로 PR 리뷰(정확성·테스트·보안·프로젝트 규칙, 재확인). 캡처 이미지(before/after/motion)는 diff 대상에서 빼고 코드·문서 위주.
2. 회귀 확인: 화면 구조를 많이 바꿨다(Monitor.tsx·Layout.tsx·IncidentSummary.tsx 신규). 기존 기능·문구·상태(로딩·빈·오류·완료·결과 미확인·해결됨)·AI 요청문 복사 경로·초점 이동이 빠지거나 바뀌지 않았는지, 새 컴포넌트가 공용 표시 함수만 쓰는지, `dangerouslySetInnerHTML` 없음, 요청문 내용(6.0) 불변.
3. 디자인 검수(디자인 가이드 7단계, 반대 모델): after 캡처를 직접 열어 본다 — 색이 쉽앤핑 토큰만인지(새 하드코딩 색 없음), 대비, 한글 줄바꿈(keep-all, 한두 글자 줄), 390px 가로 넘침, 버튼 위계(주 행동 하나), 소개 페이지 구성·양 등장, 모션(transform·opacity만, 200~400ms, prefers-reduced-motion에서 꺼짐, 키보드 동작엔 없음).
4. QA 도구(`web/qa/`, devDependency 추가)가 앱 번들·CI에 영향 없는지, 가짜 값이 비밀값 검사에 걸릴 모양이 아닌지.
5. PR 본문 '사용자 결정 필요' 항목에 대한 의견(추천 하나).

## 보고 (마지막 메시지, 한국어)
판정 tests/review/security pass·fail · 심각도 순 지적(파일:줄) · 디자인 차이 표 · 사용자 결정 항목 추천.
