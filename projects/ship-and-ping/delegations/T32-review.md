# 쉽앤핑 T32 검증 — 기기 간 로그인 승인 (보안 종합 1관점)

너는 검증 에이전트다. **고치지 않는다. 지적만 한다.** 커밋·push·머지·PR 댓글 금지. 테스트는 다시 돌리지 말고 CI(7개 통과) 근거. **짧게**: reviewflow 4관점 대신 보안·정확성 종합 한 번(사용자가 Claude 작업량 축소 요청).
대상: PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/30 (브랜치 `feat/T32-cross-device-login`), 지시문 `prompts/tasks/T32.md`.
명령 규칙: 셸 변수·명령 치환·heredoc·인터프리터 한 줄 실행·`>` 리다이렉트 금지. 읽기는 Read, 검색은 Grep.

## 볼 것 (중요한 것만)
1. 계정 탈취 경로: 남이 내 이메일로 요청 → 내가 승인 실수 → 남의 PC 로그인. 숫자 맞추기(3회 실패 폐기)·요청 PC 정보 표시·"직접 요청하지 않았다면 거절"이 실제로 막는지. poll_secret 없이 폴링·토큰 수령 불가, 1회용·10분 만료·재사용 불가.
2. PC 세션 발급: 승인 사용자 이메일 = 요청 이메일 확인, 휴대폰 토큰을 PC로 넘기지 않음, token_hash 평문 장기 저장·로그 출력 없음, 전달 즉시 삭제.
3. 계정 존재 비노출, 요청 수 제한, CORS(WEB_ORIGIN만), 서버 키 비노출.
4. 마이그레이션 `20261126400000_login_requests.sql` 운영 적용 안전성(권한·search_path·cleanup).
5. 기존 메일 링크·비밀번호 로그인 회귀.

## 보고 (마지막 메시지, 한국어, 짧게)
판정 tests/review/security pass·fail · 높음·중간 지적만(파일:줄) · 마이그레이션 의견.
