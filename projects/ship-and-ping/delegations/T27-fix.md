# 쉽앤핑 T27 마무리 — 교차 검수 낮은 지적 4건 (같은 브랜치·같은 PR #25)

너는 Orca 작업 에이전트(Codex)다. 브랜치 `fix/T27-web-lows`(PR #25)에 커밋을 더한다. **머지 금지.**
명령은 경로를 그대로 하나씩(셸 변수·명령 치환·인터프리터 한 줄 실행 금지), 파일은 Read·Write(편집) 도구로. 시작 전 `git fetch origin` → `git merge origin/main`(rebase·강제 push 금지).

## 고칠 것 (테스트 먼저)
1. `web/src/data.ts:126`: **첫** 탈퇴 요청이 401이고 `refreshSession`이 세션 없음(AuthSessionMissingError·invalidSession)이면, 아직 아무것도 지워지지 않았으니 "탈퇴가 이미 끝났을 수 있어요"가 아니라 "다시 로그인해 주세요"(login_required). 이미 한 번 진행된 재시도(`withdrawalToken` 있음)일 때만 "이미 끝났을 수 있어요".
2. `data.ts:112`: offline 단계에서 다시 시도할 때 로컬 세션이 없으면, `withdrawalToken`이 남아 있으면 "이미 끝났을 수 있어요", 없으면 login_required — 1번과 같은 기준.
3. `web/src/onboarding.test.tsx:569,572`: 초점 단언이 이미 인증번호 칸에 초점이 있어 항상 통과 — 다른 요소(저장 버튼 등)에 먼저 초점을 둔 뒤 오류 후 초점 이동을 단언하고, `aria-invalid`도 단언. `AuthPage.tsx:58·124`의 초점 이동을 지우면 실패하는지 확인.
4. `App.tsx:323` 수정 이유(지시 2번 구현에 필요, 매니저 허락 받음)를 PR 본문과 위임 로그 T27 행에 기록.

## PR
같은 PR #25에 커밋 추가, 테스트·빌드·`gh pr checks` 통과. 머지 금지. **끝나면 반드시 worker_done**.
