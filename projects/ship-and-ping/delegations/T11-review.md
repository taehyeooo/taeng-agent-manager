# 쉽앤핑 T11 검증 — 제출 산출물 문서 PR 교차 검수 (구현은 Codex)

너는 검증 에이전트다. **고치지 않는다. 지적만 한다.** 커밋·push·머지·PR 댓글 금지.
대상: PR https://github.com/ship-and-ping/ship-and-ping-backend/pull/22 (브랜치 `docs/T11-deliverables`) — README.md·CLAUDE.md·db.md·docs/위임로그/김태형.md·prompts/README.md·prompts/tasks/T11.md
기준: 지시문 `prompts/tasks/T11.md`, PRD, 기능명세서 최신판, `supabase/migrations/`, `worker/`, `web/package.json`, `.github/workflows/`, `scripts/`.
명령 규칙: 셸 변수·명령 치환·heredoc·인터프리터 한 줄 실행·`>` 리다이렉트 금지. 읽기는 Read, 검색은 Grep. 필요한 경우 문서의 실행 명령이 실제 스크립트·package.json·워크플로와 맞는지만 대조(실행은 선택).

## 할 일
1. `/reviewflow:review` 4관점(특히 프로젝트 규칙·정확성)으로 PR 리뷰.
2. 사실 대조: README 실행 방법 명령·변수 이름이 실제와 맞는지, 고른 메뉴 표(Q6 보관 7일→30일→1년, 베타 상한 100·20·3·300MB, D4 이메일·비밀번호+링크+Google 예정, 메일 테스트 발신 한계)가 최신 결정과 맞는지, AI 사용 지도가 실제 작업 이력(T1~T10·T21·T22·D1~D6·S1·S2·운영 작업)과 맞는지, db.md가 마이그레이션(20261126000000·20261126100000 포함)과 맞는지.
3. 위임 로그: 모든 행이 6칸(목표·프롬프트·결과·검증·수정·배운점 한줄)을 채웠는지, 근거(PR·prompts/tasks)와 어긋나는 서술, 과장(하지 않은 검증을 했다고 쓴 곳).
4. 개인정보·비밀값: 이메일 주소·키 모양·계정 ID가 문서에 없는지.

## 보고 (마지막 메시지, 한국어)
판정 tests/review/security pass·fail · 심각도 순 지적(파일:줄) · 사실과 다른 서술 목록.
