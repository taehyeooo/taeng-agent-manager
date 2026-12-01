# 매니저 레포 — '끝난 작업 폴더 정리' 규칙 추가 + Codex 강도 high

너는 Orca 작업 에이전트(Codex)다. 레포 `taeng-agent-manager`의 새 작업 폴더에서 일하고 PR까지 만든다. **머지 금지.** main은 보호 규칙(PR·CI 2개 필수). 표준 라이브러리만.
명령은 경로를 그대로 하나씩(셸 변수·명령 치환·인터프리터 한 줄 실행 금지), 파일은 Read·Write(편집) 도구로. `projects/` 아래 상태 파일은 건드리지 않는다.

## 사용자 지시 (2026-11-26)
"이거 방금 폴더 지운거 매니저 에이전트에 등록해줄수있어? 끝난 적업은 정리해다랄고" — 작업이 끝나면 그 작업 폴더(워크트리)를 정리하는 것을 매니저 규칙으로.

## 할 일
1. `AGENTS.md` '위임' 절(또는 '신뢰 계층' 뒤)에 짧은 규칙 추가:
   - 작업 PR이 main에 합쳐지고 `am task set --status done`까지 하면, 그 작업의 구현·검수 워크트리를 **Mac·Windows 모두 바로 정리**한다.
   - 정리 전 저장 안 된 변경(`git -C <경로> status --porcelain`)이 있으면 지우지 않고 보고한다.
   - 명령: `orca worktree rm --worktree "path:<경로>" --force --delete-branch` (Windows는 `--environment windows`). 합쳐진 브랜치만 지워진다.
   - 진행 중 작업, 개발 서버용 폴더(`*-devserver`), 원본 레포는 남긴다.
   - worker_done을 받으면 `orca orchestration worker-release --dispatch <id>`로 작업자 터미널도 정리한다(끝난 터미널이 쌓이면 Mac CPU 과부하).
2. `config/agents.json`: `codex_effort`를 `high`로, `_codex_model_설명`에 "사용자 지시 2026-11-26 '다 코덱스 아스트라 6.2 높음 써줘'(그 전 2026-11-25~26 medium)"와 이력을 남긴다. 관련 테스트가 있으면 맞춘다.
3. `tests/`에 AGENTS.md 문구 검사 테스트가 있으면 갱신. `python -m unittest discover -s tests` 통과.

## PR
브랜치 `docs/cleanup-worktrees-rule`, 커밋 타입 `docs:`, PR 제목 `docs: 끝난 작업 폴더 정리 규칙과 Codex 강도 high`. CI 통과 확인. 머지 금지. **끝나면 반드시 worker_done**.
