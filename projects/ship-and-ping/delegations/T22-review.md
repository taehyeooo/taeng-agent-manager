# 쉽앤핑 T22 검증 — 이메일·비밀번호 로그인 PR 교차 검수 (구현은 Codex)

너는 검증 에이전트다. **코드를 고치지 않는다. 지적만 한다.** 커밋·push·머지·PR 댓글 금지.

대상: PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/20 (브랜치 `feat/T22-password-login`)
기준: 지시문 `prompts/tasks/T22.md`(사용자 결정: 아이디=이메일, 비밀번호 추가, 메일 링크 유지), 기능명세서 최신판 S1·S11·6.0, `docs/monitoring-service-ux.md`, `docs/design-system.md`

## 명령 규칙
셸 변수·명령 치환·heredoc·인터프리터 한 줄 실행·`>` 리다이렉트 금지. 경로를 그대로, 읽기는 Read, 검색은 Grep. 테스트는 CI(database·docs·secrets·web 통과)를 근거로. 막히면 `orca orchestration ask`.

## 할 일
1. `/reviewflow:review`로 PR 리뷰(정확성·테스트·보안·프로젝트 규칙, 재확인).
2. 보안: 비밀번호가 Supabase Auth 밖(상태·로그·localStorage·URL·오류 문구)에 남지 않는지, 로그인·가입·비밀번호 찾기에서 **계정 존재 여부가 드러나지 않는지**(문구·응답 시간 분기·화면 전환 차이), 재설정 링크 처리(`/reset-password`에서 세션 확인, 만료·재사용 안내, 리디렉트 주소가 현재 사이트로 고정되어 열린 리디렉트가 없는지), 중복 제출 방지, `autocomplete` 속성, 비밀번호 보기 토글이 제출 후 남지 않는지.
3. 기존 흐름 회귀: 메일 링크 로그인 유지, 로그인 후 이동, 로그아웃, S11 비밀번호 만들기/바꾸기(링크로만 가입한 회원), 탈퇴 경로 영향 없음.
4. 메일 양식(`supabase/templates/*.html`): `{{ .ConfirmationURL }}` 포함, 인라인 스타일·table 기반, 한글 줄바꿈(keep-all), 개인정보·키 없음, 세 양식 문구가 맞는지.
5. 문서(PRD·기능명세서·UX 문서) 변경이 사용자 결정과 일치하는지, 소개 문구 갱신.
6. 디자인: 쉽앤핑 토큰만, 390px·키보드·초점, 오류·진행·완료 상태.

## 보고 (마지막 메시지, 한국어)
판정 tests/review/security pass·fail · 심각도 순 지적(파일:줄) · 운영 설정 목록 의견.
