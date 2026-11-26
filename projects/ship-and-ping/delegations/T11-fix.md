# 쉽앤핑 T11 수정 — 교차 검수 지적 + main(T22 병합) 반영 (같은 브랜치·같은 PR #22)

너는 Orca 작업 에이전트(Codex)다. 브랜치 `docs/T11-deliverables`(PR #22)에 커밋을 더한다. **머지 금지.**
명령은 경로를 그대로 하나씩(셸 변수·명령 치환·인터프리터 한 줄 실행 금지), 파일은 Read·Write(편집) 도구로. 먼저 `prompts/tasks/T11.md`.

## 순서
1. `git fetch origin` → `git merge origin/main`(rebase·강제 push 금지). main에 T21(#19)·T22(#20, 이메일·비밀번호 로그인)가 들어왔다. 위임 로그 겹침은 **양쪽 행 모두 보존**.
2. 아래 지적 수정.

## 고칠 것 (Claude reviewflow 검수)
### 중간
- `README.md:111` D6 행: "1차가 얕아 2차 요청"은 **매니저(Claude Code) 판단**이다(사용자는 자는 중). README:114 정의상 '사람이 한 일/사용자 결정'에 넣지 말고 매니저 판단으로. 사용자가 한 일은 "레퍼런스 3곳 추천대로 선택, 색은 쉽앤핑 색으로, 비교 페이지 보고 병합 결정".
- `README.md:83` D4: main의 PRD·기능명세서(T22에서 갱신)와 **같은 문장**으로 맞춘다. Google 로그인은 웹 코드(`web/src/data.ts` Google OAuth)에 이미 있다 — "예정"이 아니라 "코드 있음, 운영 Google 설정은 아직" 등 사실대로.
### 낮음
- `README.md:82` D3 근거: Resend 무료 플랜이지만 지금은 테스트 발신이라 가입 메일 주소로만 간다는 한계와 모순 없이(도메인 연결은 나중, 사용자 결정 2026-11-26).
- `README.md:38` 웹 환경 변수: 공개 키는 `sb_publishable_` 접두, `VITE_INGEST_URL`은 HTTPS만(앱 시작 코드가 http면 설정 화면), 로컬 http Supabase 주의.
- `AGENTS.md:23-24` "T3/T5에서 추가" 같은 남은 예정 문구를 실제로.
- 위임 로그 S2 행(:206·:214) 배운 점 칸의 결과 수치는 결과 칸으로 옮기고 배운 점은 한 줄 교훈으로.
- AI 사용 지도 '운영 설정' 행에 근거(매니저 레포 기록 대신 레포 안 근거: `docs/verification/`, `supabase/templates/`, PR 번호)를 단다.
- T21·T22 행을 AI 사용 지도·위임 로그에 완료로 반영(T22 검수 미통과 → 수정 → 재검증 통과 사례 포함).

## PR
같은 PR #22에 커밋 추가, `bash scripts/check-deliverables.sh`·`gh pr checks` 통과. 머지 금지. **끝나면 반드시 worker_done**.
