# 쉽앤핑 T25 마무리 — 교차 검수 지적 반영 (같은 브랜치·같은 PR #21)

너는 Orca 작업 에이전트(Codex)다. 브랜치 `chore/T25-deploy-prep`(PR #21)에 커밋을 더한다. **머지 금지. 실제 배포·로그인 금지.**
명령은 경로를 그대로 하나씩(셸 변수·명령 치환·인터프리터 한 줄 실행 금지), 파일은 Read·Write(편집) 도구로. 먼저 `prompts/tasks/T25.md`.
시작 전 `git fetch origin` → `git merge origin/main`(T21·T22 병합분 반영, rebase·강제 push 금지). README.md·위임 로그는 T11 담당이라 건드리지 않는다.

## 고칠 것 (Claude reviewflow 검수)
### 중간
1. `docs/deploy.md:25·41`: 메일 — 지금은 Resend 테스트 발신(`onboarding@resend.dev`)이라 **Resend 계정 소유자 메일로만** 간다(사용자 결정 2026-11-26: 도메인 연결은 나중). 배포 후 확인 단계에서 가입·재설정 메일은 그 주소로만 확인 가능하다고 명시, 실제 사용자 대상은 자체 도메인 인증(Resend DNS 기록)과 Supabase Custom SMTP 발신 주소 변경이 필요하다는 절 추가. 비밀번호 재설정 리디렉트(`/reset-password`, T22로 추가됨)도 Supabase 리디렉트 목록에.
2. `web/vite.config.ts:24`: pages 모드 치환 후 `.invalid` 주소가 남으면 빌드 실패하는 검사와, `--mode pages` 빌드 테스트(또는 CI 단계) 추가.
### 낮음
3. `docs/deploy.md:11` GitHub production 환경에 Required reviewers(사용자 본인) 설정 안내.
4. `.github/workflows/deploy.yml:41` 배포 토큰을 배포 단계에만 env로(빌드·npm ci 단계에 노출하지 않기).
5. origin 정규식 throw 분기 테스트.
6. `worker/wrangler.toml:19` Cron 식과 `worker/src/cron.rs` 분기 일치 테스트(매분 evaluate·하루 cleanup_daily).
7. `.github/workflows/worker.yml`에 `wrangler deploy --dry-run --env production` 단계(로그인 불필요한 범위).
8. `prompts/tasks/T25.md`에 마무리 내용 추가.

## PR
같은 PR #21에 커밋 추가, `gh pr checks` 통과. 머지 금지. **끝나면 반드시 worker_done**.
