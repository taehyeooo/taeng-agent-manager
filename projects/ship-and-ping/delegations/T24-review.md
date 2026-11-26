# 쉽앤핑 T24 검증 — 정제·보안 후속 묶음 PR 교차 검수 (구현은 Codex)

너는 검증 에이전트다. **고치지 않는다. 지적만 한다.** 커밋·push·머지·PR 댓글 금지.
대상: PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/23 (브랜치 `fix/T24-sanitize-followups`). 지시문 `prompts/tasks/T24.md`.
기준: 기능명세서 4.2·4.3·6.0, `docs/specs/sanitize-vectors.json`, `db.md`.
명령 규칙: 셸 변수·명령 치환·heredoc·인터프리터 한 줄 실행·`>` 리다이렉트 금지. 읽기는 Read, 검색은 Grep. CI(7개 통과) 근거.

## 할 일
1. `/reviewflow:review` 4관점.
2. 정제 규칙(Rust·web·DB 세 곳)이 공통 시험표와 **동일하게** 동작하는지: Bearer 값 전부 가림, JSON 따옴표 자격 증명(이름이 token/key/secret/password/passwd/pwd로 끝남), 유닉스 시각 10·13자리 보존과 **실제 전화번호는 여전히 가림**(경계 사례 누락 여부), 기존 규칙 회귀(짧은 접두 sk_/pk_/rk_ 경계, sp_·sb_ 접두, 이메일). 오탐·누락 사례를 직접 몇 개 생각해 시험표에 있는지 확인.
3. 새 마이그레이션 두 건: 기존 함수 덮어쓰기 범위·권한·search_path, 운영(20261126100000까지 적용됨)에 적용해도 안전한지, 이미 저장된 데이터에 영향.
4. 탈퇴 중복 방지·메일 예약 실패 그룹 격리 변경의 정확성과 테스트.
5. 카드 번호 '사용자 결정 필요' 선택지 설명이 공정한지.
## 보고 (마지막 메시지, 한국어)
판정 tests/review/security pass·fail · 심각도 순 지적(파일:줄) · 마이그레이션 운영 적용 의견.
