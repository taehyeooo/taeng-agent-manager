# T85 수정 1 — PR #80 검수 지적 반영 (브랜치 feat/T85-connect-prompt-by-stack, 머지 금지)

너는 작업 에이전트(Claude Code)다. 같은 브랜치에 커밋, 일반 push → worker_done. **병합 금지.**
셸 변수·명령 치환·인터프리터 실행 대신 경로를 그대로 쓰고 Read·Write·Edit 도구를 사용하세요(sed -i·heredoc 금지, 커밋 메시지는 Write로 파일에 쓰고 `git commit -F`). check-deliverables.sh·qa:shots는 가드에 막히니 매니저에게 `orca orchestration ask`로 부탁. 테스트 먼저.
동시에 T88(supabase/)이 돈다 — supabase/는 건드리지 말 것.

## 먼저 읽기
검수 보고: `/private/tmp/claude-501/-Users-gimtaehyeong-orca-workspaces-ship-and-ping-backend-ship-and-ping-T85-review/a22dc190-7d5d-4bc9-a925-3f1682cc2135/scratchpad/T85-review.md` (지적 1~6, 정책 5)

## 고칠 것
1. [높음·보안] **키는 하나의 선택으로만 정한다.** "내 앱 종류"가 키를 결정한다: Next.js·Node·Spring·Python·기타 → 서버 키, 브라우저만 → 공개 키. "브라우저만 / 서버 있음" 버튼은 **"잘 모르겠어요"를 골랐을 때만** 보이고, 그때도 하나를 고르기 전에는 요청문 복사를 막는다(모를 때 서버 키를 기본으로 주면 브라우저 앱이 서버 키를 번들에 넣을 수 있어서). 휴대폰 앱 안내 문단은 "종류에서 서버 언어를 골라 주세요"로.
2. [높음·보안] 브라우저 가이드의 "공개 키라 VITE_·NEXT_PUBLIC_ 접두사를 붙여도 돼" 문장은 키가 공개 키(sp_pub_)일 때만 들어가게 buildConnectPrompt에서 키 종류로 막는다. 서버 키 요청문에는 절대 들어가지 않는다는 테스트.
3. [중간·테스트] 어긋난 조합 테스트: 종류 고른 뒤 버튼 조작 불가/무효, browser+서버 키 조합이 만들어지지 않음, 기본 화면(잘 모르겠어요) 요청문 길이 고정.
4. [낮음] "기타(Go 등)"는 서버 키.
5. [낮음] 브라우저만: 빌드 도구 없는 앱이면 app_version은 배포 버전 번호(또는 커밋 해시)를 설정 파일 상수로, 공개 키는 설정 파일에 둬도 된다는 한 줄.
6. [낮음] 판단표에 Next.js Pages Router(pages/api)와 src/app 구조 추가.
7. 정책 5의 나머지((2) 수집 쪽 dropped_resources, (3) 배너)는 이번 범위 아님 — PR 설명 "후속"에 적기.

## 보고 (worker_done)
지적별 고친 내용, 새 테스트, web 테스트·타입·린트, CI(gh pr checks 80), 화면 캡처가 필요하면 매니저에게 요청한 결과.
