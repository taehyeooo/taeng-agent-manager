# 쉽앤핑 T61 마무리 — PR #56 최신 main 병합 (배포 승인됨)

너는 Orca 작업 에이전트(Codex)다. 이전 작업자가 멈춰서 이어받는다. PR #56 브랜치 `feat/T61-install-onboarding`(ee59b51, 검수 통과)에 최신 origin/main을 병합하고 `git push origin HEAD:feat/T61-install-onboarding`(강제 push 금지). **머지 금지.** Windows — Rust·DB는 CI, 웹은 로컬.
명령은 경로를 그대로 하나씩(셸 변수·명령 치환·인터프리터 한 줄 실행 금지), 파일은 Read·Write(편집) 도구로. 먼저 `prompts/tasks/T61.md`와 `git log -5 --oneline origin/main`을 읽는다.

## 할 일
1. main에 들어간 T54(서버 기록)·T55(문제 종류)·T56(MCP)·T57(십자선)·T58(토스트·로그인 복귀)·T59(대기 시간)·T62(프로필 규칙·silent 근거)를 **모두 보존**하고, T61 설치 흐름(설치 안내 메일·QR·/install·코드 로그인·푸시 켜기)을 그 위에 올린다. 특히 App.tsx 로그인 복귀(T58)와 T61 홈 화면 앱 첫 실행 흐름이 함께 동작해야 한다.
2. T61 마이그레이션(20261128006100_install_mail.sql, 20261128006101_mobile_mail.sql)은 아직 운영 미적용. main의 가장 늦은 마이그레이션(2026112900xxxx)보다 **뒤 시각으로 파일 이름만 바꿔** 적용 순서를 보장(내용은 main 함수 변경과 충돌 없게 확인).
3. 전체 웹 테스트·빌드·린트, PR CI 전부 통과. 
4. `orca orchestration worker_done`: 병합 커밋, 충돌 해결 요약, 최종 마이그레이션 파일 이름 목록과 적용 순서, Supabase 메일 양식 파일 경로(가입 확인·Magic Link·비밀번호 복구·재인증).
