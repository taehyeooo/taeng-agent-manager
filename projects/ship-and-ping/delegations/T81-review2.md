# T81 재검수 — PR #79 수정 1(cc494bc) 확인, 리뷰만

너는 검증 에이전트(Claude Code)다. 구현·수정한 세션과 다른 세션이다. **코드 수정·커밋·push·병합 금지.**
셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read 도구를 사용하세요. 가드에 막히면 `orca orchestration ask`.

## 볼 것
- 1차 검수 보고: `/private/tmp/claude-501/-Users-gimtaehyeong-orca-workspaces-ship-and-ping-backend-ship-and-ping-T81-review/03b29e35-22e8-4547-82d0-22a92710ca8a/scratchpad/T81-review.md` (지적 6건)
- 수정 커밋: `gh pr view 79 -R ship-and-ping/ship-and-ping-backend --json commits`, `git show cc494bc`(이 워크트리 브랜치 fix/T81-prompt-feedback), `gh pr checks 79`.

## 확인
1. 지적 6건이 실제로 고쳐졌는지 하나씩(파일:줄 근거).
2. 고치면서 새로 생긴 문제: busy 판단 기준(CPU≥85·대기≥50·cpu_high)이 S2(CPU 11%, 대기 0%)를 여전히 "코드 원인"으로, 시험 1(CPU 100%, 대기 54%)을 "용량"으로 판정하는지 — 스냅샷이나 테스트로 확인. isReleaseVersion이 커밋 해시·semver를 빠뜨리지 않는지.
3. 보안: 새 문구에 정제 안 된 값이 들어가지 않는지, 데이터 묶음·안전 문장 유지.

## 보고 (worker_done)
판정: 통과 / 고칠 것 있음. 지적별 확인 결과 한 줄, 새 지적(심각도·파일:줄), 테스트·보안·리뷰 각각 pass/fail.
