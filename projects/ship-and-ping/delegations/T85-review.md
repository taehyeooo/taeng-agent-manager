# T85 검수 — PR #80 (앱 종류별 연결 요청문) 리뷰만, 코드 수정 금지

너는 검증 에이전트(Claude Code)다. 구현한 세션과 다른 세션이다. **코드 수정·커밋·push·병합 금지.**
셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read 도구를 사용하세요. 가드에 막히면 `orca orchestration ask`.

## 볼 것
- `gh pr view 80 -R ship-and-ping/ship-and-ping-backend`, `gh pr diff 80`, `gh pr checks 80`.
- 요구 사항: `/Users/gimtaehyeong/orca/workspaces/taeng-agent-manager/쉽엔핑-대장-에이전트/projects/ship-and-ping/delegations/T85.md`와 추가 지시 2건(User-Agent 명시·403 1010 해석, 서버 표본 resources 400).
- 실제 시험에서 막힌 곳: `/Users/gimtaehyeong/orca/workspaces/taeng-agent-manager/쉽엔핑-대장-에이전트/docs/ship-and-ping/요청문-기록/2026-11-30-nextjs-연결·실패-시험.md`, `…/2026-11-30-python·브라우저-연결·실패-시험.md`.
- 수집 서버 실제 규격: `worker/src/ingest.rs`(허용 필드·error_kind·resources 조건·키 종류).

## 관점
1. 정확성: 종류별 요청문이 수집 서버가 실제로 받는 형식과 일치하는지(필드·error_kind 값·resources 조건·User-Agent), Spring(Trova) 요청문에서 빠진 핵심이 없는지(전/후 비교), "잘 모르겠어요" 판단표가 맞는지.
2. 보안: 키 취급 문구(서버 키는 서버에만, 브라우저 공개 키 안내, NEXT_PUBLIC_ 금지), 개인정보 비수집 규칙, 데이터-지시 분리 문장 유지. 요청문이 AI에게 키를 출력·커밋하게 만들 여지가 없는지.
3. 테스트: 종류별 스냅샷·길이 비교가 충분한지.
4. 화면: `web/qa/` 캡처(매니저가 qa:shots 실행)가 있으면 390px에서 선택지가 깨지지 않는지.
5. 남은 정책 질문: resources가 "서버 키 + platform server"에서만 받아지는데 화면 기본 키가 공개 키라 서버 앱 사용자가 서버 표본을 못 보내는 구조 — 이게 사용자에게 어떤 영향인지 한 단락으로 정리(고칠 방향 제안만).

## 보고 (worker_done)
판정: 통과 / 고칠 것 있음. 지적(심각도·파일:줄·이유·방향), 테스트·보안·리뷰 각각 pass/fail, 5번 정책 정리.
