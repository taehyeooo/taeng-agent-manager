# 쉽앤핑 T61 검수 — PR #56 휴대폰 알림 설치 온보딩 (Codex 다른 세션, 코드 수정 금지)

너는 검수 에이전트(Codex)다. **코드를 고치지 말고 지적만** 한다. PR: https://github.com/ship-and-ping/ship-and-ping-backend/pull/56 (브랜치 feat/T61-install-onboarding). 지시문: 레포 `prompts/tasks/T61.md`. 명령은 경로를 그대로 하나씩, 파일은 Read 도구로. 웹은 로컬, Rust·DB는 `gh pr checks 56`.

## 볼 것 (4관점)
1. 정확성: 진입점(가입 직후·앱 홈 배너 닫기·알림 설정), QR 로컬 생성, 설치 안내 메일(본인만·10분 1회·하루 5회), /install 기기 분기(iPhone Safari·다른 브라우저/메일 내장·Android·PC·standalone), 홈 화면 앱 6자리 코드 로그인(기존 가입자만·시도 제한·만료), 푸시 켜기(버튼 탭으로만 권한 요청)→시험 알림→왔나요 확인, VAPID 없을 때 '준비 중' 상태.
2. 테스트: 위 분기·제한을 실제로 고정하는지, 변형 검사.
3. **보안**: 메일 본문·링크에 토큰·키 없음, 메일 발송 API 권한(타인 주소로 못 보냄)·남용 제한(사용자별·IP 우회), OTP 무차별 대입·계정 존재 여부 노출, 새 의존성(QR) 버전·라이선스·크기, 새 마이그레이션 권한(service_role/owner, search_path=''), 운영 Supabase Auth 설정 변경이 필요하면 무엇인지 명확히.
4. 완성도·규칙: `docs/design/qa/install-onboarding/index.html` 캡처·녹화(390 우선, 다크, 200% 글자, reduced-motion), 공유 아이콘이 애플 아이콘 복사가 아닌지, T58(App.tsx 로그인 복귀)과 충돌 지점.

## 보고
`orca orchestration worker_done`으로: 결론, 지적(심각도·파일:줄·재현), CI 결과, 배포 전 운영에서 사람이 해야 할 설정 목록. PR 댓글 금지.
