# T81 수정 1 — PR #79 검수 지적 반영 (브랜치 fix/T81-prompt-feedback, 머지 금지)

너는 작업 에이전트(Claude Code)다. PR #79 검수에서 나온 지적을 고친다. 같은 브랜치에 커밋, 일반 push → worker_done. **병합 금지.**
셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read·Write·Edit 도구를 사용하세요(sed -i·heredoc 금지, 커밋 메시지는 Write로 파일에 쓰고 `git commit -F`). check-deliverables.sh는 가드에 막히니 돌리지 말 것. 가드에 막히면 `orca orchestration ask`.
동시에 T83 수정(PR #78, supabase/)이 돈다 — supabase/는 건드리지 말 것.

## 먼저 읽기
검수 보고 전문: `/private/tmp/claude-501/-Users-gimtaehyeong-orca-workspaces-ship-and-ping-backend-ship-and-ping-T81-review/03b29e35-22e8-4547-82d0-22a92710ca8a/scratchpad/T81-review.md`

## 고칠 것 (테스트 먼저)
1. [중간] `issue-prompt.ts:448` codeCause 분기: repeated_server_error 같은 'code' 판단이어도 서버가 바빴으면(cpu_high, CPU≥85%, 처리 전 대기≥50%) 서버 확인 지시를 남긴다. 과부하 때 SERVICE_UNAVAILABLE·커넥션풀 예외가 반복되는 경우를 코드 원인으로만 몰지 않게.
2. [중간] `incident-diagnosis.ts:101` 30분 창 배포(release) 판단도 같은 부하 검사를 거친다 — 바쁘면 "배포 직후 → 코드 원인"으로 올리지 않는다.
3. [낮음] `incident-diagnosis.ts:88` Math.max(NaN, x)로 CPU 한 열만 있는 분이 버려지는 문제.
4. [낮음] `issue-prompt.ts:164` '요청이 줄어서 생긴 문제 아니에요'가 원인을 단정 — 사실만 말하는 문장으로(예: "앱 전체 요청이 평소보다 적어요. 시험·한산한 시간일 수 있어요").
5. [낮음] `issue-prompt.ts:286` 흐름 표의 배포 표시가 시각형 버전 값에도 붙는 문제 — 버전 식별값이 바뀐 분에만.
6. [낮음] 테스트 보강: code 판단 + 고부하, 흐름 표 CPU≥85, versionFirstSeen NULL, unconfirmed '그중' 순서.

## 보고 (worker_done)
지적별 고친 내용 한 줄, 새 테스트, web 테스트·타입·린트, CI(gh pr checks 79), 커밋.
